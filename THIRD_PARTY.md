# Third-party components, licences and generated code

## Runtime dependencies

| Component | Used for | Licence | Required? |
|---|---|---|---|
| Python 3.10+ standard library (`http.server`, `sqlite3`, `json`, `hashlib`, `urllib`, `threading`, ...) | everything in the default setup | PSF License | yes |
| SQLite (bundled with Python) | default local test database | Public domain | yes |
| [gspread](https://github.com/burnash/gspread) >= 6 | Google Sheets storage adapter | MIT | **optional**, only with `STORAGE_BACKEND=google_sheets` (`requirements-sheets.txt`) |
| google-auth and requests (installed by gspread) | Sheets authentication and HTTP | Apache 2.0 | optional, transitive |

| [Pyodide](https://pyodide.org) 0.27.2 | runs the Python workflow in the browser for the GitHub Pages demo only | MPL-2.0 | demo site only (fetched at build time in CI, not committed) |

The web UI uses no external CSS or JavaScript libraries, fonts or CDNs. Mermaid in `docs/architecture.md` is rendered by GitHub's viewer and is not part of the application.

## Development and documentation tools (not shipped)

| Tool | Used for | Licence |
|---|---|---|
| Google Chrome (headless) + Playwright | capturing the screenshots in `docs/screenshots/` and rendering `docs/architecture.png` | Chrome: proprietary freeware; Playwright: Apache 2.0 |

## Generated code disclosure

All source code, tests, configuration, sample data and documentation in this repository were **generated with AI assistance using Claude (Anthropic) via Claude Code**, working from the assignment brief. The generated code was executed and checked: the full unit/integration test suite, the six-scenario runner against the real HTTP server, and headless-browser screenshots of the form and dashboard at desktop and mobile widths.

## Data

All names, companies, email addresses (reserved `.test` domain), phone numbers and shipments are synthetic. No real client, customer or shipment data and no credentials are included.
