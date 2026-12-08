# Working on Equipment MCP

## Non-negotiables

- Before adding a tool or a client, check official documentation of the installed versions
- Keep test coverage high. Every tool's underlying function has unit tests for the success path and for edge cases, including unknown ids. Keep one assert per unit test. Make sure tests are high-fidelity. Unit Tests should follow Arrange-Act-Assert Pattern. Dont only write negative tests, also show the happy path as well.
- Follow the `aaa-unit-testing` skill when writing tests.
- Follow SOLID. Prefer small types and one reason to change per module. Add packages and files when that keeps a change local.
- Never commit, push, or open a pull request without explicit human approval. Leave `misc/` untracked.
- Assignemnt rules are in misc/Assignment.pdf follow those rubrics and steps.
- Important design decisions are recorded in docs/
- Keep the code simple to read as well
- Keep model instructions in .txt files under each agent's prompts/ directory. The short validation retry instruction can stay inline. Pass user input directly and serialize structured request data in Python.
- AWS CLI will not be configured


## Code

- Python 3.12 only. Change dependencies in `pyproject.toml`, refresh `uv.lock`
- Use specific types, unions, and `TypeVar`. `typing.Any` is forbidden.
- Raise a specific exception for invalid input and missing records. Use `assert` only for internal invariants.
- Keep domain rules, MCP transport, and the agent loop in separate modules.

## Code Review Rules

Check pull request changes against all five SOLID principles. Report violations with a concrete effect on behavior, testability, or maintainability.

- **Single responsibility.** Keep eligibility and submission decisions separate from MCP request handling and database access.
- **Open/closed.** Flag changes that make adding an equipment policy or tool require edits across unrelated modules.
- **Liskov substitution.** Check that interchangeable implementations preserve the return values, error behavior, and side effects their callers rely on.
- **Interface segregation.** Flag interfaces that force callers or test doubles to depend on operations they never use.
- **Dependency inversion.** Flag direct dependencies on MCP or database implementations that prevent policy logic from being tested in isolation.

For each finding, point to the changed line, explain the impact, and suggest the smallest fix. Skip speculative abstractions.

## Checks

From the repository root, run the same checks as CI.

```sh
uv python install 3.12
uv sync --locked
uv run --locked ruff format --check
uv run --locked ruff check
uv run --locked ty check
uv run --locked pytest
```
