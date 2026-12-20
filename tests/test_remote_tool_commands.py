"""Commands that change real infrastructure, registries or many files ask in every mode.

They were classified like an ordinary edit, which AUTO allows without asking, although nothing
in Velune can undo them.
"""

from __future__ import annotations

import sys

import pytest

from velune.permissions import ExecutionMode
from velune.permissions.commands import CommandClass, classify
from velune.permissions.gate import Approval
from velune.tools.base.tool import authorize_and_execute

from ._fs_registry import gated_ctx, production_registry

ASKS = [
    # Infrastructure
    "terraform destroy -auto-approve",
    "terraform apply",
    "terraform -chdir=infra destroy",
    "terraform state rm aws_s3_bucket.b",
    "terraform workspace select prod",
    "tofu apply",
    "terragrunt run-all destroy",
    "pulumi up --yes",
    "pulumi -s prod destroy",
    "pulumi stack rm prod",
    "cdk deploy",
    "cdk destroy --force",
    "sst remove",
    "serverless deploy",
    "ansible-playbook site.yml",
    "ansible all -m shell -a reboot",
    # The program is hard to spot
    "find . -name victim -exec env rm {} +",
    "npm exec --loglevel silent -- cdk deploy",
    "npx --unknown-option value cdk deploy",
    "npx --unknown-flag cdk deploy",
    "npm exec -- aws-cdk deploy",
    "npx firebase-tools deploy",
    "npx.cmd cdk deploy",
    "npx --call='cdk deploy'",
    # Reads that print credentials
    "kubectl get secret db -o yaml",
    "kubectl get pods,secrets -o json",
    "kubectl config view --raw",
    # Words that only look like a harmless command
    "gcloud compute instances delete vm-a list --zone=us-central1-a --quiet",
    "npm unpublish list --force",
    "aws ssm get-parameter --name p --with-decryption",
    # Kubernetes
    "kubectl delete ns prod",
    "kubectl -n prod delete pod x",
    "kubectl --context get delete ns prod",
    "kubectl --unknown-option get delete ns prod",
    "kubectl apply -f x.yml",
    "kubectl rollout restart deploy/x",
    "kubectl rollout",
    "kubectl config use-context prod",
    "kubectl exec pod -- rm --help",
    "helm uninstall app",
    "helm uninstall app -h",
    "helm -n prod upgrade app chart",
    "helm repo add x https://example.invalid",
    # Clouds
    "aws ec2 terminate-instances --instance-ids i-1",
    "aws --profile prod ec2 terminate-instances --instance-ids i-1",
    "aws s3 rb s3://bucket",
    "aws s3 sync . s3://bucket",
    "aws ecr get-login-password",
    "aws cloudformation delete-stack --stack-name list",
    "gcloud projects delete p",
    "gcloud projects delete list",
    "gcloud compute instances delete vm --zone z",
    "gcloud run deploy describe",
    "gcloud projects delete list list",
    "gcloud auth print-access-token",
    "gsutil rm gs://b/x",
    "az group delete -n g --yes",
    "az account get-access-token",
    # Hosting
    "vercel",
    "vercel --prod",
    "vercel rm p --yes",
    "vercel rm list",
    "vercel env rm KEY",
    "netlify deploy",
    "fly apps destroy x",
    "heroku apps:destroy x",
    "wrangler secret put list",
    # Package registries
    "npm unpublish pkg",
    "npm --registry https://example.invalid publish",
    "npm owner add someone pkg",
    "npm dist-tag add pkg@1 latest",
    "npm token create",
    "npm pub",
    "pnpm publish",
    "pnpm --filter x publish",
    "cargo +nightly publish",
    "mvn clean deploy",
    "yarn npm publish",
    "cargo yank --version 1.0.0",
    "cargo owner --add someone",
    "gem push x.gem",
    "poetry publish",
    "uv publish",
    "python -m twine upload dist/x",
    "dotnet nuget push x.nupkg",
    "gradle publishAllPublicationsToMavenRepository",
    # Through another program
    "npx cdk destroy",
    "npx --yes vercel@latest --prod",
    "npx -p aws-cdk cdk destroy",
    "npm exec -- cdk deploy",
    "npm --prefix infra exec cdk deploy",
    'npx -c "cdk deploy"',
    "pnpm dlx wrangler deploy",
    "uv run ansible-playbook site.yml",
    "xargs -n 1 kubectl delete pod",
    "nice -n 10 terraform destroy",
    "env AWS_PROFILE=prod terraform apply",
    "AWS_PROFILE=prod terraform apply",
    'bash -c "terraform destroy"',
    "cd infra && terraform destroy",
    "TERRAFORM.EXE destroy",
    # This machine
    "find . -delete",
    "find . -name *.py -exec rm {} +",
    "find . -exec kubectl delete -f {} +",
    "rsync -a --delete a/ b/",
    "robocopy a b /MIR",
    "shutdown /s",
    "Restart-Computer",
    "systemctl stop nginx",
    "service nginx stop",
    "Stop-Service nginx",
]

DOES_NOT_ASK = [
    "terraform plan",
    "terraform init",
    "terraform validate",
    "terraform fmt",
    "terraform state list",
    "terraform destroy --help",
    "terraform --version",
    "pulumi preview",
    "cdk synth",
    "cdk diff",
    "ansible-playbook site.yml --check",
    "kubectl get pods",
    "kubectl -n prod get pods",
    "kubectl --namespace=prod logs x",
    "kubectl rollout status deploy/x",
    "kubectl config current-context",
    "helm template chart",
    "helm repo list",
    "aws s3 ls",
    "aws sts get-caller-identity",
    "aws --region eu-west-1 ec2 describe-instances",
    "gcloud projects list",
    "gcloud compute instances describe vm",
    "gcloud config list",
    "az group list",
    "az vm show --name x",
    "vercel ls",
    "vercel env ls",
    "wrangler dev",
    "npx --yes cdk synth",
    "systemctl status nginx",
    # Everyday development stays as it was
    "npm install",
    "npm install token",
    "npm test",
    "npm run build",
    "npm ci",
    "npm exec -- eslint .",
    "npm owner ls pkg",
    "rsync -a --delay-updates a b",
    "npx.cmd eslint .",
    "kubectl config view",
    "npm exec --loglevel silent -- eslint .",
    "npx --unknown-flag eslint .",
    "gcloud run services list",
    "aws ssm get-parameter --name p",
    "npx prettier --write .",
    "yarn add react",
    "pnpm install",
    "uv run pytest -q",
    "poetry run pytest",
    "cargo build --release",
    "cargo test yank",
    "python -m pytest tests",
    "python -m build",
    "python script.py publish",
    "go test ./...",
    "make deploy-docs",
    "gradle build",
    "gradle publishToMavenLocal",
    "mvn package",
    "dotnet build",
    "find . -name *.py",
    "find . -name *.py -exec grep -l x {} +",
    "rsync -a a/ b/",
]


@pytest.mark.parametrize("command", ASKS)
def test_changes_that_cannot_be_undone_are_high_risk(command):
    assert classify(command)[0] is CommandClass.HIGH_RISK, (command, classify(command))


@pytest.mark.parametrize("command", DOES_NOT_ASK)
def test_looking_and_everyday_development_are_not_high_risk(command):
    assert classify(command)[0] in (CommandClass.READ_ONLY, CommandClass.MUTATING), (
        command,
        classify(command),
    )


def test_reading_a_remote_system_still_asks_in_manual_mode():
    """The new rules only add prompts: a remote read did not become a free read."""
    for command in ("kubectl get pods", "terraform plan", "aws s3 ls"):
        assert classify(command)[0] is CommandClass.MUTATING, command


class _Approver:
    """The user's approval prompt: counts how often it is shown and always says no."""

    def __init__(self):
        self.prompts = 0

    async def __call__(self, tool_name, decision):
        self.prompts += 1
        return Approval.DENY


async def _run_in_auto(workspace, command: str) -> int:
    approver = _Approver()
    tool = production_registry(workspace).get("execute_command")
    ctx = gated_ctx(workspace, ExecutionMode.AUTO, ask=approver)
    ctx.permissions = tool.get_required_permissions()
    try:
        await authorize_and_execute(tool, ctx, command=command)
    except Exception:
        pass  # refused by the gate, or the program failed: only the prompt matters here
    return approver.prompts


async def test_auto_mode_asks_before_deleting_every_match(tmp_path):
    victim = tmp_path / "victim.tmp"
    victim.write_text("junk", encoding="utf-8")
    assert await _run_in_auto(tmp_path, "find . -name victim.tmp -delete") == 1
    assert victim.exists(), "the file was deleted although the user said no"


async def test_auto_mode_asks_before_withdrawing_a_package(tmp_path):
    assert await _run_in_auto(tmp_path, "npm unpublish velune-test-does-not-exist") == 1


async def test_auto_mode_still_runs_ordinary_commands_without_asking(tmp_path):
    (tmp_path / "hello.py").write_text("print('hi')", encoding="utf-8")
    program = "python" if sys.platform == "win32" else "python3"
    assert await _run_in_auto(tmp_path, f"{program} hello.py") == 0
