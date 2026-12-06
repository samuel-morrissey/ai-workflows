#!/usr/bin/env python3
"""Limpeza de rodada interrompida: o marcador da run e a limpeza que o le.

Quando o runner morre no meio de uma rodada, ou alguem cancela a run pela
interface, os passos de limpeza do worker (`if: failure()`, remover
work-in-progress) nao rodam: o item fica com `work-in-progress`, sem o
comentario **Rodada com falha** e sem mencao a ninguem. Este script e a
logica das duas composite actions que cobrem esse caso:

- `round-marker` (`mark`): chamada logo depois que a guarda aplica
  work-in-progress, grava no item (issue ou PR) um registro com o `run_id`
  da run atual. E um comentario so por item, editado a cada rodada (editar
  nao notifica); a ultima gravacao vale;
- `round-cleanup` (`cleanup`): chamada por um job do router depois da
  etapa, no mesmo workflow run, entao a run que morreu e a propria
  `github.run_id`. Age so quando o resultado do job da etapa e `cancelled`
  ou `failure`, o item ainda tem work-in-progress e o marcador mais recente
  do item e desta run. Fora disso nao escreve nada (o log diz por que).

Quando age, tira o work-in-progress do item e diz, pelos outputs, se a
round-failure (modo `interrompida`) deve comentar e com que nota (o `undo`
nao processado). Na cadeia de um pai:

- item `[SUB-TASK]` com o pai em work-in-progress: tira o label do pai
  tambem, posta nele o **Cadeia parada** (`sub_tasks.py notify`), marcando o
  responsavel do pai, e atualiza o status (`sub_tasks.py status`);
- item que e o pai (run de planner): tira o label, posta so o **Cadeia
  parada** e atualiza o status, sem **Rodada com falha** no mesmo issue.

Nunca falha: erro de API vira `::warning::` e saida 0. Nao registra
metricas. Fala com o GitHub so por `gh api` (token em GH_TOKEN, repositorio
em GH_REPO como `owner/repo`); o sub_tasks.py e o responsible.py vem da
mesma pasta.

    interrupted.py mark <numero> --run-id <id>
    interrupted.py cleanup <numero> --result <resultado> --run-id <id>
                           [--etapa <etapa>] [--default <login>]

Outputs do `cleanup` (em $GITHUB_OUTPUT, quando definido, e no JSON da
saida): `comment` (`true` quando a round-failure deve comentar no item),
`number` e `nota`.
"""

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

REPO = os.environ.get("GH_REPO") or ""
HERE = pathlib.Path(__file__).resolve().parent
WIP = "work-in-progress"
MARKER_RE = re.compile(r"<!-- ai:round-marker run=(\d+) -->")
PARENT_RE = re.compile(r"Parte de #(\d+)")
ACT_ON = ("cancelled", "failure")
UNDO_NOTE = ("O label `undo` deste item nao foi processado: a rodada foi interrompida antes. "
             "Para desfazer, tire-o e aplique-o de novo.")


class ApiError(Exception):
    pass


def api(path, method=None, body=None, ok404=False, paginate=False):
    cmd = ["gh", "api", path]
    if method:
        cmd += ["--method", method]
    if paginate:
        cmd += ["--paginate", "--slurp"]
    stdin = None
    if body is not None:
        cmd += ["--input", "-"]
        stdin = json.dumps(body)
    result = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    if result.returncode != 0:
        err = (result.stderr or result.stdout).strip()
        if ok404 and "HTTP 404" in err:
            return None
        raise ApiError(f"gh api {method or 'GET'} {path}: {err}")
    out = json.loads(result.stdout) if result.stdout.strip() else None
    if paginate and isinstance(out, list):
        return [item for page in out for item in (page if isinstance(page, list) else [page])]
    return out


def is_bot(user):
    return bool(user) and (user.get("type") == "Bot" or user.get("login", "").endswith("[bot]"))


def run_url(run_id):
    server = os.environ.get("GITHUB_SERVER_URL") or "https://github.com"
    return f"{server}/{REPO}/actions/runs/{run_id}"


def labels_of(issue):
    return [label["name"] for label in issue.get("labels", [])]


def markers(number):
    """Comentarios de marcador do item, escritos por bot, do mais antigo ao
    mais recente, como (comentario, run_id)."""
    comments = api(f"repos/{REPO}/issues/{number}/comments", paginate=True) or []
    out = []
    for comment in comments:
        match = MARKER_RE.search(comment.get("body") or "")
        if match and is_bot(comment.get("user")):
            out.append((comment, match.group(1)))
    return out


def warn(msg):
    print(f"::warning::{msg}")


def notice(msg):
    print(f"::notice::{msg}")


def cmd_mark(args):
    if not args.number:
        notice("Marcador nao gravado: a rodada nao resolveu o item.")
        return {"number": "", "run_id": str(args.run_id)}
    url = run_url(args.run_id)
    body = (f"<!-- ai:round-marker run={args.run_id} -->\n"
            f"Rodada em execucao: {url}\n\n"
            "<sub>Registro do fluxo, atualizado a cada rodada. Se a run terminar sem limpar "
            "o `work-in-progress` (runner perdido ou run cancelada), a limpeza compara a run com "
            "este registro. Nao edite.</sub>")
    found = markers(args.number)
    if found:
        comment, current = found[-1]
        if current != str(args.run_id):
            api(f"repos/{REPO}/issues/comments/{comment['id']}", "PATCH", {"body": body})
        notice(f"Marcador da run {args.run_id} gravado no #{args.number} (comentario atualizado).")
    else:
        api(f"repos/{REPO}/issues/{args.number}/comments", "POST", {"body": body})
        notice(f"Marcador da run {args.run_id} gravado no #{args.number}.")
    return {"number": args.number, "run_id": str(args.run_id)}


class Outputs:
    """Outputs do `cleanup`, gravados a cada mudanca: se algo falhar no meio,
    o que ja aconteceu (o label tirado do item) ainda chega a round-failure."""

    def __init__(self, number):
        self.values = {"comment": "false", "number": str(number or ""), "nota": ""}
        self.write()

    def set(self, **kw):
        self.values.update(kw)
        self.write()

    def write(self):
        path = os.environ.get("GITHUB_OUTPUT")
        if not path:
            return
        with open(path, "a", encoding="utf-8") as handle:
            for key, value in self.values.items():
                handle.write(f"{key}={value}\n")


def sibling(script, *args):
    """Roda um script irmao (sub_tasks.py, responsible.py) e devolve o stdout."""
    result = subprocess.run([sys.executable, "-I", str(HERE / script), *args],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise ApiError(f"{script} {args[0]}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def parent_logins(parent, default):
    try:
        resp = json.loads(sibling("responsible.py", str(parent), "--default", default or ""))
        return " ".join(resp.get("logins") or [])
    except (ApiError, ValueError) as err:
        warn(f"Nao consegui resolver o responsavel do #{parent}; o aviso sai sem mencao. {err}")
        return ""


def stop_chain(parent, note, default):
    """Tira o work-in-progress do pai, atualiza o status e posta o aviso."""
    api(f"repos/{REPO}/issues/{parent}/labels/{WIP}", "DELETE")
    try:
        sibling("sub_tasks.py", "status", str(parent), "--chain", "parada", "--note", note)
    except ApiError as err:
        warn(f"Nao consegui atualizar o status do #{parent}: {err}")
    sibling("sub_tasks.py", "notify", str(parent), "--kind", "parada", "--note", note,
            "--logins", parent_logins(parent, default))
    notice(f"Cadeia do #{parent} parada: aviso postado.")


def parent_of(number, item):
    if not (item.get("title") or "").startswith("[SUB-TASK]"):
        return None
    parent = api(f"repos/{REPO}/issues/{number}/parent", ok404=True)
    if parent:
        return parent["number"]
    match = PARENT_RE.search(item.get("body") or "")
    return int(match.group(1)) if match else None


def is_parent(number, item):
    if item.get("pull_request") is not None:
        return False
    subs = api(f"repos/{REPO}/issues/{number}/sub_issues?per_page=1", ok404=True) or []
    return bool(subs)


def cmd_cleanup(args):
    out = Outputs(args.number)
    if args.result not in ACT_ON:
        notice(f"Limpeza nao agiu: o resultado da etapa foi `{args.result or 'vazio'}`, nao `cancelled` nem `failure`.")
        return out.values
    if not args.number:
        notice("Limpeza nao agiu: a rodada nao resolveu o item; nao ha o que limpar.")
        return out.values
    number = args.number
    item = api(f"repos/{REPO}/issues/{number}")
    labels = labels_of(item)
    if WIP not in labels:
        notice(f"Limpeza nao agiu: o #{number} nao tem `{WIP}` (a rodada ja limpou, ou outra a terminou).")
        return out.values
    found = markers(number)
    if not found:
        notice(f"Limpeza nao agiu: o #{number} nao tem marcador de run.")
        return out.values
    current = found[-1][1]
    if current != str(args.run_id):
        notice(f"Limpeza nao agiu: o marcador do #{number} e de outra run ({current}), nao desta ({args.run_id}).")
        return out.values

    url = run_url(args.run_id)
    note = (f"Rodada interrompida (runner perdido ou run cancelada) na etapa de {args.etapa or 'implementacao'} "
            f"do #{number}, antes de terminar. Run: {url}")
    if is_parent(number, item):
        # Run de planner: o pai sai da cadeia, e o aviso dela basta.
        stop_chain(number, note, args.default)
        notice(f"Rodada interrompida do #{number} limpa.")
        return out.values

    api(f"repos/{REPO}/issues/{number}/labels/{WIP}", "DELETE")
    out.set(comment="true", nota=UNDO_NOTE if "undo" in labels else "")
    notice(f"Rodada interrompida do #{number}: `{WIP}` removido.")

    parent = parent_of(number, item)
    if parent:
        try:
            parent_issue = api(f"repos/{REPO}/issues/{parent}")
            if WIP in labels_of(parent_issue):
                stop_chain(parent, note, args.default)
            else:
                notice(f"O pai #{parent} nao esta em cadeia; so o #{number} foi limpo.")
        except ApiError as err:
            warn(f"Nao consegui parar a cadeia do pai #{parent}: {err}")
    return out.values


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subs = parser.add_subparsers(dest="cmd", required=True)
    p = subs.add_parser("mark")
    p.add_argument("number")
    p.add_argument("--run-id", required=True)
    p = subs.add_parser("cleanup")
    p.add_argument("number")
    p.add_argument("--result", default="")
    p.add_argument("--run-id", required=True)
    p.add_argument("--etapa", default="")
    p.add_argument("--default", default="")
    args = parser.parse_args()
    args.number = args.number.strip().lstrip("#")
    try:
        if not REPO:
            raise ApiError("GH_REPO (owner/repo) e obrigatorio.")
        result = {"mark": cmd_mark, "cleanup": cmd_cleanup}[args.cmd](args)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as err:  # noqa: BLE001 - nunca derruba o job
        print(f"::warning::{args.cmd} #{args.number or '?'}: {err}")
    sys.exit(0)


if __name__ == "__main__":
    main()
