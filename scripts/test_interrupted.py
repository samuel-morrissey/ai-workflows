#!/usr/bin/env python3
"""Testes da limpeza de rodada interrompida (scripts/interrupted.py e as
actions round-marker e round-cleanup) e do modo "interrompida" da
round-failure, sem gh nem rede: um `gh` falso com estado no lugar do real,
servindo tambem o sub_tasks.py e o responsible.py que a limpeza chama.

    python3 scripts/test_interrupted.py
"""

import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_workflows import ACTION as ROUND_FAILURE, Run as RoundFailureRun, composite_run  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "interrupted.py"
MARKER_ACTION = ROOT / ".github" / "actions" / "round-marker" / "action.yml"
CLEANUP_ACTION = ROOT / ".github" / "actions" / "round-cleanup" / "action.yml"
ROUND_FAILURE_USES = "samuel-morrissey/ai-workflows/.github/actions/round-failure@main"
BOT = {"login": "github-actions[bot]", "type": "Bot"}
WIP = "work-in-progress"

# gh falso com estado: os issues ficam em $FAKE_STATE (JSON) e as escritas os
# mudam. Responde as rotas do interrupted.py, do sub_tasks.py (status) e do
# responsible.py. FAKE_FAIL=all derruba toda chamada; FAKE_FAIL=write so as
# escritas.
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, re, sys
path = os.environ["FAKE_STATE"]
state = json.load(open(path))
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
method = args[args.index("--method") + 1] if "--method" in args else "GET"
fail = os.environ.get("FAKE_FAIL", "")
if fail == "all" or (fail == "write" and method != "GET") or (
        fail.startswith("write:") and method != "GET" and "/issues/%s/" % fail[6:] in args[1]):
    print("gh: Service Unavailable (HTTP 503)", file=sys.stderr); sys.exit(1)
if args[0] != "api":
    print("gh falso: comando inesperado: %s" % " ".join(args), file=sys.stderr); sys.exit(2)
route = args[1]
body = json.loads(sys.stdin.read()) if "--input" in args else None
issues = state["issues"]
def save():
    json.dump(state, open(path, "w"))
def out(data):
    print(json.dumps(data)); sys.exit(0)
def notfound():
    print("gh: Not Found (HTTP 404)", file=sys.stderr); sys.exit(1)
def view(n):
    i = issues[n]
    return {"number": int(n), "title": i["title"], "body": i.get("body", ""), "state": "open",
            "labels": [{"name": l} for l in i["labels"]], "user": i.get("user", {"login": "claude", "type": "Bot"}),
            "assignees": i.get("assignees", []), "node_id": "I_" + n,
            **({"pull_request": {}} if i.get("pr") else {})}
r = "repos/o/r"
if route == r:
    out({"default_branch": "main"})
m = re.fullmatch(r + r"/issues/(\d+)", route)
if m:
    out(view(m.group(1))) if m.group(1) in issues else notfound()
m = re.fullmatch(r + r"/issues/(\d+)/parent", route)
if m:
    p = issues.get(m.group(1), {}).get("parent")
    out({"number": p}) if p else notfound()
m = re.fullmatch(r + r"/issues/(\d+)/sub_issues(\?per_page=\d+)?", route)
if m:
    out([view(str(n)) for n in issues.get(m.group(1), {}).get("subs", [])])
m = re.fullmatch(r + r"/issues/(\d+)/dependencies/blocked_by\?per_page=100", route)
if m:
    out([])
m = re.fullmatch(r + r"/pulls\?head=o:(\S+)&state=all&per_page=20", route)
if m:
    out([])
m = re.fullmatch(r + r"/issues/(\d+)/labels/([\w-]+)", route)
if m and method == "DELETE":
    issues[m.group(1)]["labels"].remove(m.group(2)); save(); out([])
m = re.fullmatch(r + r"/issues/(\d+)/comments(\?per_page=100)?", route)
if m:
    comments = issues[m.group(1)].setdefault("comments", [])
    if method == "POST":
        state["next_id"] = state.get("next_id", 900) + 1
        c = {"id": state["next_id"], "body": body["body"], "user": dict(state.get("me", {"login": "github-actions[bot]", "type": "Bot"})),
             "html_url": "https://github.com/o/r/issues/%s#issuecomment-%d" % (m.group(1), state["next_id"])}
        comments.append(c); save(); out(c)
    out([comments] if "--paginate" in args else comments)
m = re.fullmatch(r + r"/issues/comments/(\d+)", route)
if m and method == "PATCH":
    for i in issues.values():
        for c in i.get("comments", []):
            if c["id"] == int(m.group(1)):
                c["body"] = body["body"]; c["edited"] = c.get("edited", 0) + 1; save(); out(c)
    notfound()
print("gh falso: rota inesperada: %s %s" % (method, route), file=sys.stderr); sys.exit(2)
'''


def issue(title, labels=(), **kw):
    return {"title": title, "labels": list(labels), **kw}


def marker_comment(run_id, cid=500, user=BOT):
    return {"id": cid, "body": f"<!-- ai:round-marker run={run_id} -->\nqualquer texto",
            "user": dict(user), "html_url": f"https://github.com/o/r/issues/1#issuecomment-{cid}"}


class Harness(unittest.TestCase):
    """Roda o interrupted.py (ou o passo de uma action) com o gh falso."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="interrupted-"))
        gh = self.tmp / "bin" / "gh"
        gh.parent.mkdir()
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.state_file = self.tmp / "state.json"
        self.log_file = self.tmp / "log"
        self.output = self.tmp / "output"

    def env(self, fail="", extra=None):
        self.output.write_text("")
        e = {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "FAKE_STATE": str(self.state_file),
             "FAKE_GH_LOG": str(self.log_file), "FAKE_FAIL": fail, "GH_TOKEN": "x", "GH_REPO": "o/r",
             "GITHUB_OUTPUT": str(self.output), "GITHUB_SERVER_URL": "https://github.com"}
        e.update(extra or {})
        return e

    def setstate(self, issues):
        self.state_file.write_text(json.dumps({"issues": {str(k): v for k, v in issues.items()}}))
        if self.log_file.exists():
            self.log_file.unlink()

    def state(self):
        return json.loads(self.state_file.read_text())["issues"]

    def calls(self):
        return self.log_file.read_text().splitlines() if self.log_file.exists() else []

    def writes(self):
        return [c for c in self.calls() if "--method" in c]

    def outputs(self):
        return dict(l.split("=", 1) for l in self.output.read_text().splitlines() if "=" in l)

    def script(self, *args, fail=""):
        # Com -I, como a action chama: o diretorio do script nao entra no path.
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], env=self.env(fail),
                              capture_output=True, text=True, cwd=self.tmp)

    def mark(self, number, run_id, fail=""):
        return self.script("mark", str(number), "--run-id", str(run_id), fail=fail)

    def cleanup(self, number, result, run_id="123", etapa="implementacao", default="", fail=""):
        return self.script("cleanup", str(number), "--result", result, "--run-id", str(run_id),
                           "--etapa", etapa, "--default", default, fail=fail)


class Marker(Harness):
    """Criterio 1: o marcador grava a run e a limpeza o reconhece."""

    def test_marcador_gravado_e_reconhecido_pela_limpeza(self):
        self.setstate({46: issue("[FEAT] x", [WIP])})
        proc = self.mark(46, 777)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        comments = self.state()["46"]["comments"]
        self.assertEqual(len(comments), 1)
        self.assertIn("<!-- ai:round-marker run=777 -->", comments[0]["body"])
        self.assertIn("https://github.com/o/r/actions/runs/777", comments[0]["body"])
        proc = self.cleanup(46, "cancelled", run_id=777)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.outputs()["comment"], "true")

    def test_nova_rodada_atualiza_o_mesmo_comentario(self):
        self.setstate({46: issue("[FEAT] x", [WIP])})
        self.mark(46, 777)
        proc = self.mark(46, 888)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        comments = self.state()["46"]["comments"]
        self.assertEqual(len(comments), 1, "duas chamadas nao criam dois comentarios")
        self.assertEqual(comments[0]["edited"], 1)
        self.assertIn("run=888", comments[0]["body"])
        self.assertNotIn("run=777", comments[0]["body"])
        # So o novo vale.
        self.log_file.unlink()
        self.cleanup(46, "cancelled", run_id=777)
        self.assertIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.writes(), [])
        self.cleanup(46, "cancelled", run_id=888)
        self.assertNotIn(WIP, self.state()["46"]["labels"])

    def test_mesma_run_de_novo_nao_cria_comentario(self):
        # Re-run da mesma run: o run_id e o mesmo e o registro continua um so.
        self.setstate({46: issue("[FEAT] x", [WIP])})
        self.mark(46, 777)
        self.mark(46, 777)
        self.assertEqual(len(self.state()["46"]["comments"]), 1)

    def test_marcador_de_humano_nao_vale(self):
        human = {"login": "ana", "type": "User"}
        self.setstate({46: issue("[FEAT] x", [WIP], comments=[marker_comment(123, user=human)])})
        self.cleanup(46, "cancelled", run_id=123)
        self.assertIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.writes(), [])
        # E o marcador do fluxo e outro comentario, nao o do humano.
        self.mark(46, 777)
        comments = self.state()["46"]["comments"]
        self.assertEqual(len(comments), 2)
        self.assertIn("run=123", comments[0]["body"])

    def test_marcador_no_pr(self):
        self.setstate({70: issue("Corrige x", [WIP], pr=True)})
        self.mark(70, 777)
        self.assertIn("run=777", self.state()["70"]["comments"][0]["body"])

    def test_api_falhando_nao_derruba(self):
        self.setstate({46: issue("[FEAT] x", [WIP])})
        proc = self.mark(46, 777, fail="all")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("::warning::", proc.stdout)


class CleanupActs(Harness):
    """Criterios 2, 3 e 6: quando age, o que muda no item."""

    def item(self, labels=(WIP,), **kw):
        return issue("[FEAT] x", labels, comments=[marker_comment(123)], **kw)

    def test_cancelled_tira_o_label_e_pede_o_comentario(self):
        self.setstate({46: self.item()})
        proc = self.cleanup(46, "cancelled")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.writes(), ["api repos/o/r/issues/46/labels/work-in-progress --method DELETE"])
        out = self.outputs()
        self.assertEqual(out["comment"], "true")
        self.assertEqual(out["number"], "46")
        self.assertEqual(out["nota"], "")

    def test_failure_tem_o_mesmo_efeito(self):
        self.setstate({46: self.item()})
        proc = self.cleanup(46, "failure")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.outputs()["comment"], "true")

    def test_undo_nao_processado_vira_nota_e_o_label_fica(self):
        self.setstate({46: self.item(labels=(WIP, "undo", "ready-for-agent"))})
        self.cleanup(46, "cancelled")
        self.assertEqual(self.state()["46"]["labels"], ["undo", "ready-for-agent"])
        nota = self.outputs()["nota"]
        self.assertIn("`undo`", nota)
        self.assertIn("nao foi processado", nota)
        self.assertIn("tire-o e aplique-o de novo", nota)
        self.assertEqual(self.writes(), ["api repos/o/r/issues/46/labels/work-in-progress --method DELETE"])

    def test_pr_tambem_e_limpo(self):
        self.setstate({70: issue("Corrige x", [WIP], pr=True, comments=[marker_comment(123)])})
        self.cleanup(70, "cancelled", etapa="correcao de PR")
        self.assertNotIn(WIP, self.state()["70"]["labels"])
        self.assertEqual(self.outputs()["comment"], "true")

    def test_marcador_mais_recente_vale(self):
        comments = [marker_comment(123, cid=500), marker_comment(999, cid=501)]
        self.setstate({46: issue("[FEAT] x", [WIP], comments=comments)})
        self.cleanup(46, "cancelled")
        self.assertIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.writes(), [])


class CleanupSkips(Harness):
    """Criterio 4: fora das tres condicoes, nenhuma escrita."""

    def assertNoop(self, proc, motivo):
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.outputs().get("comment"), "false")
        self.assertRegex(proc.stdout, r"::notice::.*" + motivo)

    def test_success_e_skipped_nao_agem(self):
        for result in ("success", "skipped", ""):
            self.setstate({46: issue("[FEAT] x", [WIP], comments=[marker_comment(123)])})
            proc = self.cleanup(46, result)
            self.assertNoop(proc, "resultado")
            self.assertEqual(self.calls(), [], "nem le o issue")
            self.assertIn(WIP, self.state()["46"]["labels"])

    def test_sem_work_in_progress_nao_age(self):
        # `failure` comum: o worker ja tirou o label e comentou.
        self.setstate({46: issue("[FEAT] x", ["ready-for-agent"], comments=[marker_comment(123)])})
        self.assertNoop(self.cleanup(46, "failure"), WIP)

    def test_marcador_de_outra_run_nao_age(self):
        self.setstate({46: issue("[FEAT] x", [WIP], comments=[marker_comment(999)])})
        self.assertNoop(self.cleanup(46, "cancelled"), "outra run")
        self.assertIn(WIP, self.state()["46"]["labels"])

    def test_sem_marcador_nao_age(self):
        self.setstate({46: issue("[FEAT] x", [WIP], comments=[{"id": 1, "body": "oi", "user": BOT}])})
        self.assertNoop(self.cleanup(46, "cancelled"), "marcador")
        self.assertIn(WIP, self.state()["46"]["labels"])

    def test_sem_numero_nao_age(self):
        self.setstate({})
        proc = self.cleanup("", "cancelled")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.outputs().get("comment"), "false")


def chain(sub_labels=(WIP,), parent_labels=(WIP, "ready-for-agent"), parent_comments=()):
    """Pai #40 (autora humana) com a sub-task #46 (do bot) e #47."""
    return {
        40: issue("[SPEC] pai", parent_labels, subs=[46, 47], user={"login": "dona", "type": "User"},
                  comments=list(parent_comments)),
        46: issue("[SUB-TASK] fatia", sub_labels, parent=40, body="Parte de #40",
                  comments=[marker_comment(123)]),
        47: issue("[SUB-TASK] outra", [], parent=40, body="Parte de #40"),
    }


class CleanupChain(Harness):
    """Criterios 7 e 8: a cadeia do pai."""

    def notices(self, parent="40"):
        return [c["body"] for c in self.state()[parent].get("comments", []) if c["body"].startswith("## Cadeia parada")]

    def status(self, parent="40"):
        return [c for c in self.state()[parent].get("comments", []) if "<!-- ai:sub-tasks-status -->" in c["body"]]

    def test_sub_task_com_pai_em_cadeia_para_a_cadeia(self):
        self.setstate(chain())
        proc = self.cleanup(46, "cancelled")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        st = self.state()
        self.assertNotIn(WIP, st["46"]["labels"])
        self.assertNotIn(WIP, st["40"]["labels"])
        self.assertIn("ready-for-agent", st["40"]["labels"])
        notices = self.notices()
        self.assertEqual(len(notices), 1)
        self.assertIn("**Responsavel:** @dona", notices[0])
        self.assertRegex(notices[0], r"(?i)\*\*Motivo:\*\* rodada interrompida")
        self.assertIn("#46", notices[0])
        self.assertIn("https://github.com/o/r/actions/runs/123", notices[0])
        status = self.status()
        self.assertEqual(len(status), 1)
        self.assertIn("**Cadeia:** parada", status[0]["body"])
        self.assertIn("https://github.com/o/r/actions/runs/123", status[0]["body"])
        # O Rodada com falha da sub-task e da round-failure, pelo output.
        self.assertEqual(self.outputs()["comment"], "true")
        self.assertEqual(self.outputs()["number"], "46")

    def test_status_existente_e_editado(self):
        old = {"id": 300, "body": "<!-- ai:sub-tasks-status -->\n## Sub-tasks\n**Cadeia:** em andamento",
               "user": BOT}
        self.setstate(chain(parent_comments=[old]))
        self.cleanup(46, "cancelled")
        status = self.status()
        self.assertEqual(len(status), 1)
        self.assertEqual(status[0]["id"], 300)
        self.assertIn("**Cadeia:** parada", status[0]["body"])

    def test_sub_task_fora_de_cadeia_so_limpa_ela(self):
        self.setstate(chain(parent_labels=("ready-for-agent",)))
        self.cleanup(46, "cancelled")
        st = self.state()
        self.assertNotIn(WIP, st["46"]["labels"])
        self.assertEqual(st["40"].get("comments", []), [])
        self.assertFalse([w for w in self.writes() if "/issues/40/" in w])
        self.assertEqual(self.outputs()["comment"], "true")

    def test_planner_morto_no_pai_posta_so_cadeia_parada(self):
        issues = chain(sub_labels=())
        issues[40]["comments"] = [marker_comment(123)]
        self.setstate(issues)
        proc = self.cleanup(40, "cancelled")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        st = self.state()
        self.assertNotIn(WIP, st["40"]["labels"])
        notices = self.notices()
        self.assertEqual(len(notices), 1)
        self.assertRegex(notices[0], r"(?i)rodada interrompida")
        self.assertIn("https://github.com/o/r/actions/runs/123", notices[0])
        self.assertIn("@dona", notices[0])
        self.assertEqual(self.outputs()["comment"], "false", "sem Rodada com falha no pai")
        self.assertFalse([c for c in st["40"]["comments"] if c["body"].startswith("## Rodada com falha")])

    def test_aviso_falhando_no_pai_ainda_comenta_na_sub_task(self):
        # Escrita no pai falhando depois de limpar a sub-task: so aviso.
        self.setstate(chain())
        proc = self.cleanup(46, "cancelled", fail="write:40")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("::warning::", proc.stdout)
        self.assertNotIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.outputs()["comment"], "true")
        self.assertEqual(self.outputs()["number"], "46")


class CleanupApiFailure(Harness):
    """Criterio 9: a API falhando vira aviso e o passo termina com sucesso."""

    def test_leitura_falhando(self):
        self.setstate({46: issue("[FEAT] x", [WIP], comments=[marker_comment(123)])})
        proc = self.cleanup(46, "cancelled", fail="all")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("::warning::", proc.stdout)
        self.assertIn("HTTP 503", proc.stdout)
        self.assertEqual(self.outputs()["comment"], "false")

    def test_escrita_falhando(self):
        self.setstate(chain())
        proc = self.cleanup(46, "cancelled", fail="write")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("::warning::", proc.stdout)
        self.assertIn(WIP, self.state()["46"]["labels"])
        self.assertEqual(self.outputs()["comment"], "false")


class ActionShape(unittest.TestCase):
    """As duas actions compostas: inputs, script da mesma ref e a ligacao com a round-failure."""

    def test_marker_chama_o_script_da_mesma_ref(self):
        text = MARKER_ACTION.read_text()
        self.assertIn("INTERRUPTED_PY: ${{ github.action_path }}/../../../scripts/interrupted.py", text)
        self.assertIn("RUN_ID: ${{ github.run_id }}", text)
        self.assertIn("EVENT_NUMBER: ${{ github.event.issue.number || github.event.pull_request.number }}", text)
        self.assertIn("PAYLOAD_NUMBER: ${{ github.event.client_payload.issue }}", text)
        self.assertRegex(text, r"(?m)^  number:\n")

    def test_cleanup_recebe_os_inputs_do_brief(self):
        text = CLEANUP_ACTION.read_text()
        for name in ("etapa", "result", "retomar", "default_responsible", "number"):
            self.assertRegex(text, r"(?m)^  %s:\n" % name, name)
        self.assertIn("INTERRUPTED_PY: ${{ github.action_path }}/../../../scripts/interrupted.py", text)
        self.assertIn("RUN_ID: ${{ github.run_id }}", text)
        self.assertIn("EVENT_NUMBER: ${{ github.event.issue.number || github.event.pull_request.number }}", text)
        self.assertIn("PAYLOAD_NUMBER: ${{ github.event.client_payload.issue }}", text)

    def test_cleanup_comenta_pela_round_failure_no_modo_interrompida(self):
        text = CLEANUP_ACTION.read_text()
        block = text.split("uses: " + ROUND_FAILURE_USES, 1)
        self.assertEqual(len(block), 2, "a limpeza reusa a round-failure")
        before = block[0].rsplit("    - ", 1)[1]
        self.assertIn("if: steps.limpar.outputs.comment == 'true'", before)
        self.assertIn("continue-on-error: true", before)
        after = block[1]
        self.assertIn("modo: interrompida", after)
        self.assertIn("number: ${{ steps.limpar.outputs.number }}", after)
        self.assertIn("nota: ${{ steps.limpar.outputs.nota }}", after)
        self.assertIn("etapa: ${{ inputs.etapa }}", after)
        self.assertIn("retomar: ${{ inputs.retomar }}", after)
        self.assertIn("default_responsible: ${{ inputs.default_responsible }}", after)

    def test_round_failure_tem_os_inputs_novos_com_padrao_de_hoje(self):
        text = ROUND_FAILURE.read_text()
        self.assertRegex(text, r'(?m)^  modo:\n(?:    .*\n)*?    default: "falha"$')
        self.assertRegex(text, r'(?m)^  nota:\n(?:    .*\n)*?    default: ""$')
        self.assertIn("MODO: ${{ inputs.modo }}", text)
        self.assertIn("NOTA: ${{ inputs.nota }}", text)

    def run_step(self, action, env):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="act-"))
        (tmp / "step.sh").write_text(composite_run(action))
        fake = tmp / "fake.py"
        fake.write_text("import sys; open(sys.argv[0] + '.log', 'a').write(' '.join(sys.argv[1:]) + '\\n')\n")
        e = {"PATH": os.environ["PATH"], "INTERRUPTED_PY": str(fake), "RUN_ID": "123",
             "NUMBER": "", "EVENT_NUMBER": "", "PAYLOAD_NUMBER": "", "GITHUB_OUTPUT": str(tmp / "out")}
        e.update(env)
        proc = subprocess.run(["bash", "-eo", "pipefail", str(tmp / "step.sh")], env=e,
                              capture_output=True, text=True)
        log = pathlib.Path(str(fake) + ".log")
        return proc, log.read_text() if log.exists() else ""

    def test_marker_resolve_o_numero_pelo_evento(self):
        proc, log = self.run_step(MARKER_ACTION, {"EVENT_NUMBER": "51"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(log, "mark 51 --run-id 123\n")
        _, log = self.run_step(MARKER_ACTION, {"NUMBER": "9", "EVENT_NUMBER": "51"})
        self.assertEqual(log, "mark 9 --run-id 123\n")
        _, log = self.run_step(MARKER_ACTION, {"PAYLOAD_NUMBER": "52"})
        self.assertEqual(log, "mark 52 --run-id 123\n")

    def test_cleanup_passa_resultado_e_etapa(self):
        proc, log = self.run_step(CLEANUP_ACTION, {"PAYLOAD_NUMBER": "52", "RESULT": "cancelled",
                                                   "ETAPA": "implementacao", "DEFAULT_RESPONSIBLE": "gil"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(log, "cleanup 52 --result cancelled --run-id 123 --etapa implementacao --default gil\n")

    def test_script_quebrado_nao_derruba_o_passo(self):
        for action in (MARKER_ACTION, CLEANUP_ACTION):
            proc, _ = self.run_step(action, {"NUMBER": "1", "INTERRUPTED_PY": "/nao/existe.py",
                                             "RESULT": "cancelled", "ETAPA": "x", "DEFAULT_RESPONSIBLE": ""})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("::warning::", proc.stdout)


class RoundFailureInterrupted(RoundFailureRun):
    """Criterios 2, 5, 6 e 10: o comentario do modo "interrompida"."""

    def test_frase_muda_e_nao_consulta_os_jobs(self):
        proc, log, body = self.execute(
            env={"MODO": "interrompida"}, resp='{"issue": 46, "logins": ["ana"], "rule": "author"}')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("actions/runs/123/attempts", log)
        self.assertNotIn("api repos", log)
        self.assertIn("## Rodada com falha", body)
        self.assertIn("A rodada de **implementacao** foi interrompida (runner perdido ou run cancelada) "
                      "antes de terminar.", body)
        self.assertNotIn("falhou fora do que a skill registra", body)
        self.assertNotIn("Preparar ambiente do consumidor", body)
        self.assertIn("**Responsavel:** @ana", body)
        self.assertIn("Run: https://github.com/o/r/actions/runs/123", body)
        self.assertTrue(body.endswith("corrija a causa e " + self.retomar), body)
        self.assertNotIn("::warning::", proc.stdout)

    def test_pr_marca_quem_disparou_e_termina_na_retomada(self):
        retomar = "comente `@claude` de novo no PR."
        proc, _, body = self.execute(env={"MODO": "interrompida", "IS_PR": "true", "TRIGGER_LOGIN": "revisora",
                                          "TRIGGER_TYPE": "User", "ETAPA": "correcao de PR", "RETOMAR": retomar})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("**Quem disparou a rodada:** @revisora", body)
        self.assertIn("**correcao de PR** foi interrompida", body)
        self.assertTrue(body.endswith(retomar), body)
        self.assertFalse(self.resp_log.exists())

    def test_nota_do_undo_entra_antes_do_link(self):
        nota = "O label `undo` deste issue nao foi processado."
        _, _, body = self.execute(env={"MODO": "interrompida", "NOTA": nota},
                                  resp='{"issue": 46, "logins": ["ana"], "rule": "author"}')
        self.assertIn("**Responsavel:** @ana\n\n" + nota + "\n\nRun: ", body)

    def test_sem_os_inputs_novos_o_corpo_e_o_de_hoje(self):
        _, _, today = self.execute(resp='{"issue": 46, "logins": ["ana"], "rule": "author"}')
        _, _, explicit = self.execute(env={"MODO": "falha", "NOTA": ""},
                                      resp='{"issue": 46, "logins": ["ana"], "rule": "author"}')
        self.assertEqual(today, explicit)
        self.assertEqual(today, (
            "## Rodada com falha\n\n"
            "A rodada de **implementacao** falhou fora do que a skill registra, no passo "
            "**Preparar ambiente do consumidor**.\n\n"
            "**Responsavel:** @ana\n\n"
            "Run: https://github.com/o/r/actions/runs/123\n\n"
            "Veja o log da run, corrija a causa e " + self.retomar))


class EndToEnd(Harness):
    """A limpeza e a round-failure juntas, como a action as encadeia."""

    def test_cancelled_tira_o_label_e_comenta_interrompida_com_mencao(self):
        self.setstate({46: issue("[FEAT] x", [WIP], comments=[marker_comment(123)])})
        proc = self.cleanup(46, "cancelled")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = self.outputs()
        self.assertEqual(out["comment"], "true")
        runner = RoundFailureInterrupted()
        runner.script, runner.retomar = composite_run(ROUND_FAILURE), "aplique `go` de novo."
        _, log, body = runner.execute(
            env={"MODO": "interrompida", "NUMBER": out["number"], "NOTA": out["nota"], "RETOMAR": runner.retomar},
            resp='{"issue": 46, "logins": ["samuel"], "rule": "assignees"}')
        self.assertIn("issue comment 46 --body", log)
        self.assertIn("foi interrompida", body)
        self.assertIn("**Responsavel:** @samuel", body)
        self.assertIn("Run: https://github.com/o/r/actions/runs/123", body)
        self.assertNotIn(WIP, self.state()["46"]["labels"])


class Docs(unittest.TestCase):
    def test_docstring_diz_como_rodar(self):
        self.assertIn("interrupted.py mark", SCRIPT.read_text())
        self.assertIn("interrupted.py cleanup", SCRIPT.read_text())


if __name__ == "__main__":
    unittest.main()
