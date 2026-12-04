#!/usr/bin/env python3
"""Testes do selo de configuracao, sem gh nem rede:

- o destino `status` do router.yml, avaliado com o `router_if` do
  test_workflows.py, e os dois gatilhos novos no ai.yml modelo;
- o selo no doctor: os tres estados, onde o arquivo mora no bucket, a linha
  de Markdown, `--badge` e `--from-workflow`;
- o passo "Publicar o selo de configuracao" num bash com `gh`, `aws` e
  doctor falsos;
- as docs.

    python3 scripts/test_status.py
"""

import contextlib
import io
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import doctor  # noqa: E402
from test_undo import labeled  # noqa: E402
from test_workflows import evaluate, router_if, router_jobs, workflow_run  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
MODEL = (WORKFLOWS / "ai.yml").read_text()
ROUTER = (WORKFLOWS / "router.yml").read_text()
TODAY = "2026-12-04"
PUBLIC = "https://pub.example.com/ev"
JSON_URL = PUBLIC + "/dono/app/ai-workflows.json"


def finding(item, status):
    return doctor.Finding(item, status, f"{item} {status}")


def fake_repo(bucket="s3://ev/raiz", public_url=PUBLIC, endpoint="https://s3.example.com", in_file=False):
    """Repositorio com o bucket nas variaveis ou, com in_file, no arquivo."""
    values = {"evidence_bucket": bucket, "evidence_public_url": public_url, "evidence_endpoint": endpoint}
    names = dict(zip(("evidence_bucket", "evidence_public_url", "evidence_endpoint"), doctor.VAR_NAMES))
    found = {} if in_file else {names[k]: ("workflow", v) for k, v in values.items() if v}
    return SimpleNamespace(full="dono/app", ref="main", default_branch="main", is_org=False,
                           effective=lambda key: values.get(key, "") if in_file else "",
                           variables=lambda: (found, []))


class Router(unittest.TestCase):
    """O destino novo, avaliado pelo `if` do router.yml."""

    def jobs(self):
        return {name: router_if(job) for name, job in router_jobs().items() if "    if: >" in job}

    def running(self, event_name, payload):
        return sorted(n for n, cond in self.jobs().items() if evaluate(cond, event_name, payload))

    def test_agenda_e_botao_rodam_so_o_status(self):
        self.assertEqual(self.running("schedule", {"schedule": "23 7 * * *"}), ["status"])
        self.assertEqual(self.running("workflow_dispatch", {"inputs": {}}), ["status"])

    def test_eventos_do_fluxo_nao_rodam_o_status(self):
        cond = self.jobs()["status"]
        self.assertFalse(evaluate(cond, "issues", labeled("go", labels=("ready-for-agent",))))
        self.assertFalse(evaluate(cond, "repository_dispatch", {"action": "ai-implement", "client_payload": {"issue": 5}}))
        self.assertFalse(evaluate(cond, "pull_request", {"action": "closed", "pull_request": {"merged": True}}))
        self.assertFalse(evaluate(cond, "issue_comment", {"action": "created", "comment": {"user": {"type": "User"}}}))


class AiYml(unittest.TestCase):
    def test_modelo_declara_a_agenda_e_o_botao(self):
        on = MODEL.split("\non:\n", 1)[1].split("\npermissions:\n", 1)[0]
        self.assertRegex(on, r'\n  schedule:\n    - cron: "\d+ \d+ \* \* \*"\n')
        self.assertIn("\n  workflow_dispatch:\n", on)

    def test_doctor_aponta_a_copia_sem_a_agenda(self):
        old = re.sub(r"  # Selo de configuracao:.*?  workflow_dispatch:\n", "", MODEL, flags=re.S)
        self.assertNotIn("schedule:", old)
        repo = SimpleNamespace(full="dono/app", ref="main", default_branch="main", template=MODEL,
                               ai_yml=old, inline={})
        with mock.patch.object(doctor, "model_prs", lambda r: []):
            found = doctor.check_ai_yml(repo)
        self.assertEqual(found.status, "diverge", found.detail)
        self.assertIn("desatualizado", doctor.badge([found], TODAY)["message"])


class Badge(unittest.TestCase):
    def test_tudo_ok_ou_info_e_configurado(self):
        b = doctor.badge([finding("ai-yml", "ok"), finding("bucket", "info")], TODAY)
        self.assertEqual(b, {"schemaVersion": 1, "label": "ai-workflows",
                             "message": "configurado · 2026-12-04", "color": "brightgreen"})

    def test_ai_yml_fora_do_modelo_e_desatualizado(self):
        # `manual` e o PR de atualizacao aberto, esperando o merge.
        for status in ("diverge", "manual"):
            b = doctor.badge([finding("ai-yml", status), finding("secrets", "ok")], TODAY)
            self.assertEqual((b["message"], b["color"]), ("desatualizado · 2026-12-04", "orange"), status)

    def test_desatualizado_vence_os_outros_itens(self):
        b = doctor.badge([finding("ai-yml", "diverge"), finding("secrets", "manual")], TODAY)
        self.assertTrue(b["message"].startswith("desatualizado"))

    def test_outro_item_pendente_e_incompleto(self):
        for item, status in (("secrets", "manual"), ("labels", "falta"), ("config", "diverge"), ("ai-yml", "falta")):
            b = doctor.badge([finding("ai-yml", "ok") if item != "ai-yml" else finding(item, status),
                              finding(item, status)], TODAY)
            self.assertEqual((b["message"], b["color"]), ("incompleto · 2026-12-04", "red"), item)


class BadgeReport(unittest.TestCase):
    def test_bucket_das_variaveis(self):
        r = doctor.badge_report(fake_repo(), [finding("ai-yml", "ok")], TODAY)
        self.assertEqual(r["file"]["message"], "configurado · 2026-12-04")
        self.assertEqual((r["bucket"], r["endpoint"]), ("s3://ev/raiz", "https://s3.example.com"))
        self.assertEqual(r["object"], "dono/app/ai-workflows.json")
        self.assertEqual(r["url"], JSON_URL)
        self.assertEqual(r["markdown"],
                         "[![ai-workflows](https://img.shields.io/endpoint?url="
                         "https%3A%2F%2Fpub.example.com%2Fev%2Fdono%2Fapp%2Fai-workflows.json)]"
                         "(https://github.com/dono/app/actions/workflows/ai.yml)")

    def test_bucket_do_arquivo_e_barra_no_fim_da_url(self):
        r = doctor.badge_report(fake_repo(public_url=PUBLIC + "/", endpoint="", in_file=True), [], TODAY)
        self.assertEqual((r["bucket"], r["endpoint"], r["url"]), ("s3://ev/raiz", "", JSON_URL))

    def test_sem_bucket_ou_sem_url_publica_nao_ha_selo(self):
        for repo in (fake_repo(bucket="", public_url="", endpoint=""), fake_repo(public_url="")):
            r = doctor.badge_report(repo, [finding("ai-yml", "ok")], TODAY)
            self.assertEqual((r["url"], r["markdown"]), ("", ""))
            self.assertEqual(r["file"]["message"], "configurado · 2026-12-04")

    def test_data_padrao_e_a_de_hoje_em_utc(self):
        r = doctor.badge_report(fake_repo(), [])
        self.assertRegex(r["file"]["message"], r"^configurado · \d{4}-\d{2}-\d{2}$")


class FromWorkflow(unittest.TestCase):
    ENV = {"DOCTOR_SECRET_CLAUDE_CODE_OAUTH_TOKEN": "true", "DOCTOR_SECRET_PROJECT_ENV": "false",
           "DOCTOR_SECRET_AI_APP_PRIVATE_KEY": "", "DOCTOR_VAR_EVIDENCE_BUCKET": "s3://ev",
           "DOCTOR_VAR_EVIDENCE_ENDPOINT": "", "PATH": "/bin", "DOCTOR_SECRETO": "true"}

    def test_so_o_secret_preenchido_conta(self):
        self.assertEqual(doctor.workflow_secrets(self.ENV), {"CLAUDE_CODE_OAUTH_TOKEN": "workflow"})

    def test_so_a_variavel_com_valor_conta(self):
        self.assertEqual(doctor.workflow_vars(self.ENV), {"EVIDENCE_BUCKET": ("workflow", "s3://ev")})

    def repo(self, env, from_workflow=True):
        info = {"default_branch": "main", "private": True, "owner": {"type": "Organization"}, "permissions": {}}
        with mock.patch.object(doctor, "api", lambda *a, **k: info), \
                mock.patch.object(doctor, "fetch_file", lambda *a, **k: None), \
                mock.patch.object(doctor, "gh", side_effect=AssertionError("nao pode listar pelo gh")), \
                mock.patch.dict(os.environ, env, clear=True):
            repo = doctor.Repo("dono/app", "main", os.devnull, os.devnull, from_workflow)
            return repo, repo.secrets(), repo.variables()

    def test_repo_nao_lista_pelo_gh_nem_na_organizacao(self):
        repo, secrets, variables = self.repo(self.ENV)
        self.assertEqual(secrets, ({"CLAUDE_CODE_OAUTH_TOKEN": "workflow"}, []))
        self.assertEqual(variables, ({"EVIDENCE_BUCKET": ("workflow", "s3://ev")}, []))

    def test_itens_saem_do_ambiente(self):
        repo, _, _ = self.repo(self.ENV)
        repo.config, repo.inline = {}, {}
        found = doctor.check_secrets(repo)
        # Com bucket, os dois secrets dele sao cobrados e nao chegaram.
        self.assertEqual(found.status, "manual", found.detail)
        self.assertIn("EVIDENCE_ACCESS_KEY_ID, EVIDENCE_SECRET_ACCESS_KEY", found.detail)
        self.assertIn("gh secret set EVIDENCE_ACCESS_KEY_ID -R dono/app", found.fix)
        self.assertEqual(doctor.check_vars(repo).detail, "EVIDENCE_BUCKET (workflow)")

    def test_tudo_que_chegou_fica_ok(self):
        env = dict(self.ENV, DOCTOR_SECRET_EVIDENCE_ACCESS_KEY_ID="true",
                   DOCTOR_SECRET_EVIDENCE_SECRET_ACCESS_KEY="true")
        repo, _, _ = self.repo(env)
        repo.config, repo.inline = {}, {}
        found = doctor.check_secrets(repo)
        self.assertEqual(found.status, "ok", found.detail)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN (workflow)", found.detail)


class Cli(unittest.TestCase):
    def run_main(self, argv, ai_yml=MODEL):
        seen = {}

        def repo_factory(full, ref, template, config_env, from_workflow):
            seen["from_workflow"] = from_workflow
            repo = fake_repo()
            repo.template, repo.ai_yml, repo.inline = MODEL, ai_yml, {}
            return repo
        out = io.StringIO()
        with mock.patch.object(doctor, "Repo", repo_factory), mock.patch.object(doctor, "model_prs", lambda r: []), \
                contextlib.redirect_stdout(out):
            code = doctor.main(argv)
        return code, out.getvalue(), seen

    def test_badge_grava_o_arquivo_e_soma_ao_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "badge.json")
            code, out, seen = self.run_main(["check", "dono/app", "--only", "ai-yml", "--json", "--badge", path,
                                             "--from-workflow"])
            saved = json.loads(pathlib.Path(path).read_text())
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(seen["from_workflow"])
        self.assertEqual(report["badge"]["file"], saved)
        self.assertEqual(sorted(saved), ["color", "label", "message", "schemaVersion"])
        self.assertTrue(saved["message"].startswith("configurado · "))
        self.assertEqual(report["badge"]["url"], JSON_URL)

    def test_copia_antiga_grava_desatualizado_e_sai_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "badge.json")
            code, out, _ = self.run_main(["check", "dono/app", "--only", "ai-yml", "--badge", path],
                                         ai_yml=MODEL.replace("workflow_dispatch:", ""))
            saved = json.loads(pathlib.Path(path).read_text())
        self.assertEqual(code, 1)
        self.assertTrue(saved["message"].startswith("desatualizado · "))
        self.assertIn("  selo: desatualizado · ", out)
        self.assertIn("[![ai-workflows](https://img.shields.io/endpoint?url=", out)

    def test_sem_badge_o_relatorio_nao_muda(self):
        code, out, seen = self.run_main(["check", "dono/app", "--only", "ai-yml", "--json"])
        self.assertNotIn("badge", json.loads(out))
        self.assertFalse(seen["from_workflow"])

    def test_badge_so_vale_no_check_de_um_repositorio(self):
        for argv in (["fix", "dono/app", "--badge", "x"], ["check", "--all", "dono", "--badge", "x"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                doctor.main(argv)


def status_job():
    return router_jobs()["status"]


class Shape(unittest.TestCase):
    def test_so_le_o_repositorio(self):
        perms = re.search(r"    permissions:\n((?:      .*\n)+)", status_job()).group(1)
        self.assertEqual(sorted(line.strip() for line in perms.splitlines()),
                         ["contents: read", "issues: read", "pull-requests: read"])
        self.assertNotIn("doctor.py\" fix", status_job())

    def test_baixa_o_doctor_e_cada_modulo_que_ele_importa(self):
        source = (ROOT / "scripts" / "doctor.py").read_text()
        modules = [name + ".py" for name in re.findall(r"(?m)^import (\w+)", source)
                   if (ROOT / "scripts" / (name + ".py")).is_file()]
        loop = re.search(r"for MODULO in ([^;]+); do", status_job()).group(1).split()
        self.assertEqual(sorted(loop), sorted(modules))
        self.assertIn('"$SRC/scripts/doctor.py?ref=$REF"', status_job())

    def test_doctor_roda_com_o_ambiente_do_job(self):
        job = status_job()
        self.assertIn('check "$GH_REPO" --ref "$REF" --from-workflow --json', job)
        self.assertIn('--badge "$DIR/badge.json"', job)

    def test_cada_secret_do_router_vai_so_como_presenca(self):
        declared = re.findall(r"(?m)^      ([A-Z_]+):\n        required:",
                              ROUTER.split("\n    secrets:\n", 1)[1].split("\njobs:\n", 1)[0])
        self.assertEqual(len(declared), 5)
        for name in declared:
            self.assertIn(f"          DOCTOR_SECRET_{name}: ${{{{ secrets.{name} != '' }}}}\n", status_job())

    def test_variaveis_que_o_ai_yml_repassa_chegam_ao_doctor(self):
        for var, source in (("EVIDENCE_BUCKET", "evidence_bucket"), ("EVIDENCE_PUBLIC_URL", "evidence_public_url"),
                            ("EVIDENCE_ENDPOINT", "evidence_endpoint"), ("AI_APP_CLIENT_ID", "app_client_id")):
            self.assertIn(f"          DOCTOR_VAR_{var}: ${{{{ inputs.{source} }}}}\n", status_job())
            self.assertIn(f"      {source}: ${{{{ vars.{var} }}}}\n", MODEL)


# doctor falso: grava $FAKE_BADGE no arquivo de --badge, imprime $FAKE_REPORT e
# sai com $FAKE_RC. Registra os argumentos e o ambiente DOCTOR_* que recebeu.
FAKE_DOCTOR = r'''import json, os, sys
with open(os.environ["FAKE_DOCTOR_LOG"], "w") as log:
    json.dump({"argv": sys.argv[1:], "env": {k: v for k, v in os.environ.items() if k.startswith("DOCTOR_")}}, log)
if os.environ.get("FAKE_RC") == "2":
    print("erro: dono/app: repositorio nao encontrado ou sem acesso", file=sys.stderr)
    sys.exit(2)
with open(sys.argv[sys.argv.index("--badge") + 1], "w") as fh:
    fh.write(os.environ["FAKE_BADGE"])
print(os.environ["FAKE_REPORT"])
sys.exit(int(os.environ.get("FAKE_RC") or 0))
'''

FAKE_GH = r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_GH_LOG"
case "$2" in
  *scripts/doctor.py*) [ "${FAKE_GH_FAIL:-}" = "1" ] && exit 1; cat "$FAKE_DOCTOR" ;;
  *scripts/*.py*) echo "# modulo" ;;
  *) echo "gh falso: comando inesperado: $*" >&2; exit 2 ;;
esac
'''

FAKE_AWS = r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_AWS_LOG"
printf '%s' "${AWS_DEFAULT_REGION:-}" > "$FAKE_AWS_LOG.region"
[ "${FAKE_AWS_FAIL:-}" = "1" ] && exit 1
cp "$3" "$FAKE_AWS_LOG.body"
'''


class Run(unittest.TestCase):
    """Roda o `run` do passo num bash com gh, aws e doctor falsos."""

    @classmethod
    def setUpClass(cls):
        cls.script = workflow_run(status_job())

    def execute(self, findings=None, repo=None, env=None):
        findings = findings or [finding("ai-yml", "ok"), finding("secrets", "ok")]
        badge = doctor.badge_report(repo or fake_repo(), findings, TODAY)
        report = {"repo": "dono/app", "findings": [f.as_dict() for f in findings], "badge": badge}
        tmp = tempfile.mkdtemp(prefix="st-")
        for name, text in (("gh", FAKE_GH), ("aws", FAKE_AWS)):
            path = pathlib.Path(tmp, name)
            path.write_text(text)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
        pathlib.Path(tmp, "fake_doctor.py").write_text(FAKE_DOCTOR)
        pathlib.Path(tmp, "step.sh").write_text(self.script)
        e = {"PATH": f"{tmp}:{os.environ['PATH']}", "RUNNER_TEMP": f"{tmp}/runner",
             "GITHUB_STEP_SUMMARY": f"{tmp}/summary", "GH_TOKEN": "x", "GH_REPO": "dono/app", "REF": "main",
             "FAKE_GH_LOG": f"{tmp}/gh.log", "FAKE_AWS_LOG": f"{tmp}/aws.log", "FAKE_DOCTOR": f"{tmp}/fake_doctor.py",
             "FAKE_DOCTOR_LOG": f"{tmp}/doctor.json", "FAKE_BADGE": json.dumps(badge["file"], ensure_ascii=False),
             "FAKE_REPORT": json.dumps(report, ensure_ascii=False), "FAKE_RC": str(doctor.exit_code(findings)),
             "DOCTOR_SECRET_CLAUDE_CODE_OAUTH_TOKEN": "true", "DOCTOR_VAR_EVIDENCE_BUCKET": "s3://ev/raiz",
             "AWS_ACCESS_KEY_ID": "id", "AWS_SECRET_ACCESS_KEY": "chave"}
        e.update(env or {})
        os.makedirs(e["RUNNER_TEMP"])
        proc = subprocess.run(["bash", "-e", f"{tmp}/step.sh"], env=e, capture_output=True, text=True)

        def read(name):
            path = pathlib.Path(tmp, name)
            return path.read_text() if path.exists() else ""
        return SimpleNamespace(proc=proc, out=proc.stdout, summary=read("summary"), aws=read("aws.log"),
                               region=read("aws.log.region"), body=read("aws.log.body"), gh=read("gh.log"),
                               doctor=json.loads(read("doctor.json") or "{}"))

    def test_publica_o_selo_no_bucket_e_mostra_a_linha_do_readme(self):
        r = self.execute()
        self.assertEqual(r.proc.returncode, 0, r.proc.stderr)
        self.assertEqual(r.aws.strip(),
                         f"s3 cp {r.doctor['argv'][r.doctor['argv'].index('--badge') + 1]} "
                         "s3://ev/raiz/dono/app/ai-workflows.json --no-progress --content-type application/json "
                         "--cache-control max-age=300 --endpoint-url https://s3.example.com")
        self.assertEqual(r.region, "auto")
        self.assertEqual(json.loads(r.body)["message"], "configurado · 2026-12-04")
        self.assertIn("::notice title=ai-workflows::dono/app: configurado · 2026-12-04", r.out)
        self.assertIn("## ai-workflows: configurado · 2026-12-04", r.summary)
        self.assertIn("| `ai-yml` | ok | ai-yml ok |", r.summary)
        self.assertIn(f"Selo publicado em {JSON_URL}", r.summary)
        self.assertIn("[![ai-workflows](https://img.shields.io/endpoint?url=", r.summary)

    def test_doctor_recebe_a_ref_o_alvo_e_o_ambiente_do_job(self):
        r = self.execute()
        self.assertEqual(r.doctor["argv"][:6], ["check", "dono/app", "--ref", "main", "--from-workflow", "--json"])
        self.assertEqual(r.doctor["env"], {"DOCTOR_SECRET_CLAUDE_CODE_OAUTH_TOKEN": "true",
                                           "DOCTOR_VAR_EVIDENCE_BUCKET": "s3://ev/raiz"})
        self.assertEqual(len(re.findall(r"scripts/(?:web_domains|related)\.py\?ref=main", r.gh)), 2)

    def test_pendencia_publica_o_selo_e_nao_falha_a_run(self):
        r = self.execute(findings=[finding("ai-yml", "diverge"), finding("secrets", "manual")])
        self.assertEqual(r.proc.returncode, 0, r.proc.stderr)
        self.assertEqual(json.loads(r.body)["message"], "desatualizado · 2026-12-04")
        self.assertIn("| `secrets` | manual | secrets manual |", r.summary)

    def test_sem_endpoint_usa_a_aws(self):
        r = self.execute(repo=fake_repo(endpoint=""))
        self.assertNotIn("--endpoint-url", r.aws)
        self.assertEqual(r.region, "us-east-1")

    def test_sem_bucket_so_o_resumo(self):
        r = self.execute(repo=fake_repo(bucket="", public_url="", endpoint=""))
        self.assertEqual(r.proc.returncode, 0, r.proc.stderr)
        self.assertEqual(r.aws, "")
        self.assertIn("Sem bucket com URL publica", r.summary)
        self.assertIn("| `ai-yml` | ok |", r.summary)
        self.assertNotIn("Linha do selo", r.summary)
        self.assertNotIn("::warning", r.out)

    def test_sem_credenciais_do_bucket_avisa_e_nao_envia(self):
        r = self.execute(env={"AWS_SECRET_ACCESS_KEY": ""})
        self.assertEqual((r.proc.returncode, r.aws), (0, ""))
        self.assertIn("::warning::status: Secrets EVIDENCE_ACCESS_KEY_ID/EVIDENCE_SECRET_ACCESS_KEY ausentes", r.out)
        self.assertNotIn("Linha do selo", r.summary)

    def test_upload_falhando_avisa_e_nao_falha_a_run(self):
        r = self.execute(env={"FAKE_AWS_FAIL": "1"})
        self.assertEqual(r.proc.returncode, 0, r.proc.stderr)
        self.assertIn("::warning::status: Upload para s3://ev/raiz falhou", r.out)
        self.assertNotIn("Linha do selo", r.summary)

    def test_doctor_sem_acesso_avisa_e_nao_envia(self):
        r = self.execute(env={"FAKE_RC": "2"})
        self.assertEqual((r.proc.returncode, r.aws, r.summary), (0, "", ""))
        self.assertIn("::warning::status: o doctor nao conseguiu conferir dono/app", r.out)
        self.assertIn("repositorio nao encontrado ou sem acesso", r.out)

    def test_download_falhando_avisa_e_para(self):
        r = self.execute(env={"FAKE_GH_FAIL": "1"})
        self.assertEqual((r.proc.returncode, r.aws, r.doctor), (0, "", {}))
        self.assertIn("::warning::status: nao foi possivel baixar o doctor", r.out)


class Docs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = (ROOT / "README.md").read_text()

    def test_readme_traz_o_selo_deste_repositorio(self):
        self.assertIn("[![ai-workflows](https://img.shields.io/endpoint?url=", self.readme.split("\n## ", 1)[0])

    def test_readme_explica_o_selo(self):
        section = self.readme.split("\n### Selo de configuração\n", 1)[1].split("\n## ", 1)[0]
        for text in ("`configurado`", "`desatualizado`", "`incompleto`", "`status`", "`schedule`", "`workflow_dispatch`",
                     "`<owner>/<repo>/ai-workflows.json`", "--from-workflow", "--badge", "job summary"):
            self.assertIn(text, section, text)

    def test_doctor_documenta_as_duas_opcoes(self):
        for text in ("--badge", "--from-workflow", "DOCTOR_SECRET_<NOME>=true", "DOCTOR_VAR_<NOME>=<valor>"):
            self.assertIn(text, doctor.__doc__, text)


if __name__ == "__main__":
    unittest.main()
