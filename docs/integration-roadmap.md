# Developer integration roadmap

Each step requires a regression check before the next change. Use disposable services and compare externally observable effects with the native client. Never use personal credentials in fixtures.

1. Secure Docker inspection and logs, including Compose, and signal every truncation.
2. Exclude untrusted configuration suggestions and reject invalid database ports.
3. Protect sensitive SQL projections and approval previews.
4. Strip literal credentials from Postman file imports and report omitted tests.
5. Enforce MySQL transaction boundaries and make the live SQL fixtures portable.
6. Verify credentials before replacing them and separate saved keys from verified Postman sessions.
7. Improve database discovery, outage diagnostics and recovery guidance.
8. Repair MCP configuration compatibility.
9. Improve model discovery, task routing and evidence checks, then wire the same gated source into headless runs.
10. Extend developer workflows with scoped container diagnostics, registry publishing and CI reads. Preserve explicit approvals and handle unsupported Postman assertions honestly.
11. Repeat live and model checks, run the integration suites and refresh the local code graph.

## Verification record

- Reproduced and retested the Docker argument and log leaks, aliased database fields and the MySQL rollback case with disposable services. Synthetic markers and known sensitive fields cover specific cases. Arbitrary output may still contain secrets.
- Tested saved connections with an isolated passphrase store and a separate installation. The selected regression suite passed 2,192 checks with 8 skipped. The separately enabled live Docker, PostgreSQL and MySQL suite passed all 36 checks. Compared a local registry push digest with the registry API.
- An installed local model completed six tasks in a restricted tool loop with one-time approvals. These included starting a prepared container and creating a primary key, diagnosing a restart, two database queries, a collection failure and a combined Docker, database and HTTP check. The initial read-only harness denied writes before the start event.
- The first headless model attempts produced example SQL or file searches. With the focused integration profile, the CLI queried PostgreSQL through `ask` and MySQL through `run --dry-run`. Both identified customer 2, Mo, matching the native clients. These trials used a local model, a temporary workspace and a database read allowlist.
- Use the [integration guides](integrations/overview.md) for setup and supported operations. Docker diagnostics are restricted to fixed commands. Migration preview classifies statements without running them. CSV transfers are bounded. Postman conversion supports a narrow status assertion and skips unsupported scripts.

## Remaining validation

1. Exercise the Windows credential backend in a disposable Windows profile and test loss of connectivity during commit.
2. Validate cloud authentication, pagination, rate limits and log retrieval with separate test accounts. Postman exports and local HTTP fixtures do not establish cloud behavior. Only GitHub Actions has dedicated CI reads.
3. Repeat the model trials across models and verify approval prompts in a real terminal. A list of completed operations does not verify every claim in the answer.
