"""Credentials must never appear, even partially, in diagnostic output.

Regression coverage: `/doctor` and `velune provider inspect` both used to
slice and print a fragment of the real API key (first 4-6 + last 4
characters) as a "configured" indicator. That output can end up in a pasted
bug report, a shared terminal recording, or CI logs — and even a partial key
materially narrows a brute-force search. Both surfaces must report
configured/verified *state* only, never any character of the key itself.
"""

from __future__ import annotations

import io

from rich.console import Console

from velune.providers.keystore import save_key

_SECRET = "sk-ant-super-secret-value-do-not-leak-1234567890"


def test_doctor_openai_check_never_includes_key_characters(mock_config_dir, mock_keyring):
    save_key("openai", "sk-" + "leak-me-not-1234567890", verified=True)

    from velune.cli.commands.doctor import _check_openai_api_key

    result = _check_openai_api_key()
    assert "leak-me-not" not in result["message"]
    assert result["status"] == "ok"


def test_doctor_anthropic_check_never_includes_key_characters(mock_config_dir, mock_keyring):
    save_key("anthropic", _SECRET, verified=True)

    from velune.cli.commands.doctor import _check_anthropic_api_key

    result = _check_anthropic_api_key()
    assert _SECRET not in result["message"]
    assert _SECRET[:6] not in result["message"]
    assert _SECRET[-4:] not in result["message"]
    assert result["status"] == "ok"


def test_provider_inspect_never_includes_key_characters(mock_config_dir, mock_keyring, monkeypatch):
    save_key("anthropic", _SECRET, verified=True)

    from velune.cli.commands import providers as providers_cmd

    printed: list[str] = []

    def _capture(*renderables, **_kwargs):
        # Render to text: str() of a Rich renderable is its repr, whose memory address
        # can contain the secret's last characters by chance.
        buf = io.StringIO()
        Console(file=buf, width=200, color_system=None).print(*renderables)
        printed.append(buf.getvalue())

    monkeypatch.setattr(providers_cmd.console, "print", _capture)

    providers_cmd.inspect_provider(provider_id="anthropic", no_live=True)

    joined = "\n".join(printed)
    assert _SECRET not in joined
    assert _SECRET[:6] not in joined
    assert _SECRET[-4:] not in joined
