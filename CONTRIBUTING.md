# Contributing

Thank you for helping. Bug reports and ideas are as welcome as code.

## Reporting a bug

Open an issue with what you did, what you expected and what happened. The system of the server (for example "Debian 12") and the output of
`docker compose logs backend` help a lot.

**Remove server names, addresses, user names and passwords first.** Issues are public. For a security problem, see [SECURITY.md](SECURITY.md)
instead.

## Changing the code

1. Read sections 1 to 4 of [docs/TECHNICAL.md](docs/TECHNICAL.md), and the rules in [AGENTS.md](AGENTS.md). The rules are short, and each one
   prevents a real problem on real servers.
2. Set it up as in [section 15](docs/TECHNICAL.md#15-development-setup). For a larger change, open an issue first, so that nobody works in vain.
3. Keep the change small and add a test. Never use a real server for testing: the [lab](lab/README.md) can imitate most situations.
4. Run the checks:
   ```
   cd backend && uv run ruff check . && uv run pytest -m "not lab"
   cd frontend && npm run typecheck && npm run lint && npm run build
   ```
   If you changed a script that runs on servers, a deployment or anything with SSH, start the lab and run all tests: `uv run pytest`.
5. Open a pull request that says what changed for the user, and how you tested it. A screenshot helps for anything visible.

An AI assistant may help you. You are still the one who has read the change and stands behind it.

## Good to know

- Text in the app is short, plain English. It says what happened and what to do next.
- Say what is true. If the app cannot know something, it says so.
- No real server addresses, company names or passwords in code, tests or docs.

By contributing you agree that your work is published under the [Apache License 2.0](LICENSE).
