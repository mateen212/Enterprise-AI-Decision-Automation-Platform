# File Naming Standard

## Python modules

- Use lowercase `snake_case.py` names tied to a domain or behavior (`decision_service.py`, `purchase_request_workflow.py`).
- Avoid module-number prefixes and generic names such as `new`, `final`, or `temp`.
- Keep existing package boundaries unless a real code responsibility justifies a move.

## Tests

- Keep executable tests in `backend/app/tests/` and name them `test_<domain_or_behavior>.py`.
- Test names should describe behavior, not implementation phase or module number.
- Keep synthetic fixtures close to tests or in an explicit fixture/data location; never replace test coverage with a smaller tree.

## Documentation

- Use uppercase words separated by underscores for major standalone Markdown guides and reports (`REPOSITORY_STRUCTURE.md`).
- Architecture decision records retain the stable `ADR-NNN-topic.md` pattern.
- Historical review and release reports use a descriptive scope and artifact type. Preserve the text and evidence when renaming a report.
- Workflow specification filenames use descriptive lowercase snake case.

## Configuration and frontend

- Keep conventional root names such as `README.md`, `CONTRIBUTING.md`, `.gitignore`, `docker-compose.yml`, and `.github/workflows/*.yml`.
- Use descriptive frontend asset names; keep HTML/CSS/JS references synchronized when moving assets.
- Separate test and production dependency locks by purpose.

## Alembic exception

Migration filenames and `revision`/`down_revision` values are immutable history. Do not rename, reorder, squash, regenerate, or edit an applied migration to satisfy naming style. Explain unclear legacy revisions in an inventory or report instead.

## New-file checklist

Before adding a file, identify its runtime owner, test/documentation references, and whether an existing domain is appropriate. Do not add empty directories or README placeholders without a current purpose. Update imports, links, CI, Docker/Compose, and asset references in the same change.
