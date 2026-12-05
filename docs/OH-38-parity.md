# OH-38 non-iOS parity

The exact source copy is commit `e4cc27df2160071b39f1c1217b5d28c7c691f265`. The branding and integration commit is `159de999034313f45a6e0bfcabaaa882d88f717f`.

| Input | Commit |
| --- | --- |
| SusunAI2 `main` | `42699f7660e3515fa0c6c70b84eb838959083a00` |
| Finance `chore/OH-38` at the start | `60c084c5108e2a6fb5fa22721c9d359bc0cfa99c` |
| Finance `origin/main` | `76fd01d509debe06ec001935c91a956263aaa105` |
| Hans Andreanto’s Finance `origin/feature/OH-37` | `ee0b98818774ab4e828731ef9b1b77b1fd36cb4f` |

The cleanup branch fast-forwarded to main and then to OH-37. OH-37 already contained main. The copy checkpoint matches all 269 eligible source blobs and file modes. It added 38 files, replaced 125, and matched 106 that were already identical.

## Final inventory

Of 350 tracked source paths, 247 eligible paths keep their original names. The following mapping accounts for the other 22 eligible paths and all 81 iOS-only exclusions.

| Source | Count | Final location or disposition |
| --- | ---: | --- |
| `agents/src/susunai_agents/**` | 18 | Each module has the same relative path under `agents/src/finance_agents/`. The full Voice CFO and the invoice-only entry point share the parser and tools. Chaser has one implementation. |
| `frontend/public/favicon.svg` | 1 | `frontend/index.html` uses the OH-37 paper handoff mark directly. Vite emits that SVG and its fingerprinted URL in the production build. |
| `frontend/src/assets/logo/susunai-mark.svg` | 1 | `frontend/src/assets/logo/let-jer-mark.svg`. |
| `frontend/src/assets/logo/susunai-lockup.svg`, `susunai-lockup-reverse.svg` | 2 | `let-jer-lockup.svg` and `let-jer-lockup-reverse.svg` in the same directory. They reuse Hans’s tile with Ink and Paper wordmarks. |
| `ios/**` | 46 | Swift app, widgets, Xcode project, assets, and tests. Excluded. |
| `.agents/skills/liquid-glass/**` | 29 | Apple platform design and tooling. Excluded. |
| `.agents/skills/susunai-ios/**` | 5 | iOS companion skill. Excluded. |
| `.claude/skills/liquid-glass` | 1 | Alias for the excluded Apple skill. |

107 of the final mapped files are byte-identical to the pinned source. The tree includes the migrations, synthetic samples, archived design references, product specifications, CI, and developer tools. Original mockup PNGs are retained as historical design references. Current product and screen names follow OH-37.

## Integration and verification

- Local Settings and Demo use the real API. Runtime controls require `FINANCE_LOCAL_ADMIN=true` and a loopback request. The fake-provider demo command is in [Local development](local-development.md). Invoice Design uses the API by default. The standalone design preview requires explicit opt-in.
- Finance keeps its audit investigation migration and exports, channel intake, invoice-specific voice routes, container and Vercel configuration, and greeting plugin. The container installs the same `finance-agents` distribution used by the API. The Python import is `finance_agents`. The OpenAI Agents SDK continues to own `agents`.
- Every named test function in the pinned source has a counterpart in the final suites. The historical 462-item policy sample runs as a test fixture. The app’s simulator evaluates persisted captures.
- Chrome exercised the production build with synthetic data and fake providers. Checks covered the OH-37 favicon and screen names, receipt capture and approval into Records, a saved invoice and PDF, both worker toggle directions, the Settings connection test and reindex, invoice voice confirmation dismissal, demo injection, and reset.
- The backend passed 469 tests and the agents passed 208 against disposable PostgreSQL with pgvector. Both suites ran without skips and reported one dependency deprecation warning each.
- Frontend lint, the production build, and Git whitespace checks passed. All ten screens made successful requests to their live API endpoints. The packaged API passed health and agent-graph checks with local admin disabled, and the MCP plugin passed its stdio self-test.
- The optional design checker reports the same 30 warnings on this branch and on the OH-37 branding baseline.
