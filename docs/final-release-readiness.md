# Sentinel final security and release-readiness review

This review covers the nine Python advisories and two high-severity npm package findings recorded after Phase 10, as reviewed on 7 December 2026. The backend rehearsal and frontend verification used isolated local services with fictional data.

**Backend disposition.** The backend candidate passed the authorized private rehearsal. The nine Python findings cleared, and the full backend test and API contract baseline passed. The frontend dependency exception and current release recommendation are recorded below.

## Starting point

The accepted Phase 10 baseline was 202 backend tests, 12 frontend tests and 40 application API operations. The workspace started at Git HEAD `d52626a8369d78fd7065a2e2dee256ad966887a8` with 120 approved modified or untracked entries. The sorted status-and-file inventory SHA-256 was `97A95D2B6763D9E0750729F9A461A7E92710E1CAB75129564BC6BEA51AA9A0C8`. [Phase 10 report](phase-10-production-infrastructure.md)

## Python advisory findings

The recorded Windows environment used Python 3.11.15, pip 24.0, setuptools 79.0.1 and certifi 2026.7.22. Severity below follows GitHub's reviewed advisory database. The application exposure column covers normal Sentinel processes and the separate installation or packaging context. The review used package inventories, upstream advisories and normal-path testing with patched versions.

| Finding | Severity | Applicability and prerequisites | Patched version |
| --- | --- | --- | --- |
| certifi `PYSEC-2026-4320` / `CVE-2026-144304` | Critical | Affected trust bundle can accept certificates under compromised intermediates. Interception additionally requires control of relevant network traffic and a compromised intermediate key. Sentinel can use the bundle for outbound HTTPS, so the old installed version was a release blocker. [Advisory](https://github.com/advisories/GHSA-6q48-6c7w-9gw2) | Upstream recommends 2026.10.19 or newer. Verified target 2026.11.20. |
| pip `PYSEC-2026-196` / `CVE-2026-8643` | Medium | An untrusted package can cause an entry-point file to be written outside the intended installation directory. Sentinel installs dependencies during setup and image build. Serving API requests never runs pip. [Advisory](https://github.com/advisories/GHSA-wf93-45jw-7689) | 26.1.2 |
| pip `PYSEC-2026-1795` / `CVE-2025-8869` | Medium | Applies to pip's fallback extraction on Python without PEP 706 extraction filtering. Python 3.11.15 includes that support. The pip upgrade also covers environments that could otherwise use the affected fallback. [Advisory](https://github.com/advisories/GHSA-4xh5-x5gv-qwph) | 25.3 |
| pip `PYSEC-2026-1796` / `CVE-2026-1703` | Low | Installing a malicious wheel can write outside the intended subdirectory, with the published location restrictions. This is an installation path. [Advisory](https://github.com/advisories/GHSA-6vgw-5pg2-w6jp) | 26.0 |
| pip `PYSEC-2026-2875` / `CVE-2026-3219` | Medium | A malicious file recognizable as more than one archive format can bypass expectations about what the installer will unpack. The affected surface is package installation. [Advisory](https://github.com/advisories/GHSA-58qw-9mgm-455v) | 26.1 |
| pip `PYSEC-2026-2876` / `CVE-2026-6357` | Medium | The self-update check may import code supplied by a newly installed malicious wheel. The risk is to the setup process. [Advisory](https://github.com/advisories/GHSA-jp4c-xjxw-mgf9) | 26.1 |
| pip `PYSEC-2026-3721` / `CVE-2026-13346` | Medium | Requires an untrusted package index, with particular impact to wheel-only downloads. Sentinel uses package registries only during setup or builds. [Advisory](https://github.com/advisories/GHSA-qwm4-qh6w-59xr) | 26.2 |
| setuptools `PYSEC-2026-3447` / `CVE-2026-59890` | Medium | A macOS source-distribution build on affected filesystems may include files intended for exclusion. The tested Windows and Linux setup does not create a Sentinel source distribution. [Advisory](https://github.com/advisories/GHSA-h35f-9h28-mq5c) | 83.0.0 |
| setuptools `GHSA-xmj3-9gf7-h52w` | Low | Requires Windows, untrusted wheel metadata and a legacy wheel-to-egg installation path. The reviewed setup uses regular pip wheel installation. The version was nevertheless affected. [Advisory](https://github.com/advisories/GHSA-xmj3-9gf7-h52w) | 84.1.0 |

The hash-verified bootstrap installs pip **26.3**, setuptools **84.2.1**, and certifi **2026.11.20**. It installs only the three known wheels, with no transitive dependency resolution during bootstrap. Authenticated Docker builds and backend CI bootstrap before installing dependencies. The shared backend requirements enforce a certifi floor of **2026.10.19** for ordinary installations as well. [PyPI pip release](https://pypi.org/project/pip/26.3/) · [PyPI setuptools release](https://pypi.org/project/setuptools/84.2.1/) · [PyPI certifi release](https://pypi.org/project/certifi/2026.11.20/)

The original Windows virtual environment was updated in place. All 54 other installed package versions matched their baseline. The package checks found zero known advisories in its 57 installed distributions, in 89 distributions in a fresh Windows test environment, in 76 distributions in the Linux worker image, and in 89 distributions in the observability image selected for the rehearsal. `pip check` passed in all four. Python 3.11.15 exposes the PEP 706 extraction filter. pip 26.3 also ships an internal copy of certifi 2026.10.23, which is above the advisory's recommended minimum. The scan scope is Python package metadata. A production decision still requires a scan of the selected operating-system and service image digests and verification of the chosen build recipe. The root Dockerfile is the existing hosted demo recipe and was kept outside the rehearsal.

## Original frontend findings and scope

The dependency review used a disposable copy of the frozen manifest, lockfile and installed dependencies.

| Package | Severity and prerequisites | Recommended remediation |
| --- | --- | --- |
| `source-map-js 1.2.1` | High. Parsing an attacker-controlled indexed source map can stall the Node process. Vite 8.2.2 pulls it in through PostCSS 8.5.26. The copied production build produced zero map files, and the hosted Python runtime serves prebuilt assets. | With separate frontend approval, resolve `source-map-js` to at least 1.2.2, then rerun the audit, frontend tests and production build. [CVE-2026-93749](https://github.com/advisories/GHSA-68fv-2mgg-jv7q) |
| `vite 8.2.2` | High in npm's grouped result. Vite is a declared development dependency and a peer dependency of `@vitejs/plugin-react` 6.1.1, which is why the production-only lockfile audit includes it. Sentinel's dev configuration binds to `127.0.0.1`. The hosted Python runtime serves prebuilt browser assets, and the private backend image contains no Vite server. | With separate frontend approval, update to a supported Vite release that clears the six advisories. They are all fixed as of 8.2.4 on the 8.2 branch. npm proposed 8.4.1. Review peer compatibility and retest the final lockfile. |

| Vite advisory | Severity | Affected development configuration |
| --- | --- | --- |
| [CVE-2026-112942](https://github.com/advisories/GHSA-587h-7wmj-h5pm) | High | A Windows editor-launch integration with an attacker-reachable path input can bypass the file check and compound the Windows command-handling issue. Treat Windows developer sessions as exposed if they accept untrusted editor inputs. |
| [CVE-2026-112943](https://github.com/advisories/GHSA-698v-4r3x-3vcv) | Medium | Windows editor launch with attacker influence over a filename and its execution context. |
| [CVE-2026-112944](https://github.com/advisories/GHSA-r825-w8mm-5pxw) | Medium | Editor launch with an attacker-controlled path and an editor that interprets the path as a command-line flag. |
| [CVE-2026-112945](https://github.com/advisories/GHSA-9jrq-w75r-8gcw) | Low | An application serving inline modules through a custom development middleware flow. Sentinel uses Vite's default single-page application flow. |
| [CVE-2026-112946](https://github.com/advisories/GHSA-rq7h-c2jc-7f22) | Medium | A network-exposed development server on a non-Windows host with a project import that matches a readable host path. |
| [CVE-2026-112947](https://github.com/advisories/GHSA-vfpm-58rq-9qcg) | Medium | A network-exposed Vite server running in Node.js or Deno. The affected development response can disclose a file's first four bytes. |

The affected frontend execution paths were outside the backend-only rehearsal. During that review the frontend dependency files were frozen. The subsequent update was explicitly authorized for these two packages.

## Frontend dependency remediation

| Package | Previous | Updated | Scope and justification |
| --- | --- | --- | --- |
| `source-map-js` | 1.2.1 | 1.2.2 | Transitive through PostCSS 8.5.26, which is used by Vite and the CSS toolchain. The existing `^1.2.1` range accepts the first patched version. The lockfile records that version without an override or new direct dependency. [GHSA-68fv-2mgg-jv7q](https://github.com/advisories/GHSA-68fv-2mgg-jv7q) |
| `vite` | 8.2.2 | 8.2.4 | Direct development dependency and peer of `@vitejs/plugin-react` 6.1.1. Its React plugin's `^8.0.0` peer range accepts the update, as does Vitest 4.1.11. Version 8.2.4 is the first patched release on the locked 8.2 branch for all six advisories above. The manifest pins the tested version in place of `latest`. [Vite 8.2.4 release](https://github.com/vitejs/vite/releases/tag/v8.2.4) |

The six Vite findings correspond to `GHSA-587h-7wmj-h5pm`, `GHSA-698v-4r3x-3vcv`, `GHSA-r825-w8mm-5pxw`, `GHSA-9jrq-w75r-8gcw`, `GHSA-rq7h-c2jc-7f22` and `GHSA-vfpm-58rq-9qcg`. The full installed tree was checked with `npm ls --all`. The lockfile comparison and npm audit both show the same graph size of 157 dependencies, including optional platform entries. Both clean Windows installations added 113 packages. Only the two reviewed versions and their package integrity information changed.

| Audit scope | Before | After |
| --- | --- | --- |
| Full `npm audit` | 2 high and 2 moderate package entries | 0 high and 2 moderate package entries |
| `npm audit --omit=dev` | 2 high package entries | 0 findings |

The remaining moderate package entries are `@vitest/mocker 4.1.11` and its parent `vitest 4.1.11`. They were present in the original lockfile. Both advisories concern the browser mocking server. One requires access to an unauthenticated mock-management endpoint. The other affects file access through the Windows redirect handling. The checked test script runs `vitest run` and does not expose a browser mocking server. A separately authorized move to Vitest 4.1.12 is the upstream same-major remediation for both advisories. Review the full audit again after that change. [GHSA-qxg6-89mg-rqv8](https://github.com/advisories/GHSA-qxg6-89mg-rqv8) · [GHSA-xp26-3454-mjgp](https://github.com/advisories/GHSA-xp26-3454-mjgp) · [Vitest 4.1.12 release](https://github.com/vitest-dev/vitest/releases/tag/v4.1.12)

### Frontend build and browser verification

The exact final manifest and lockfile passed `npm ci` in a fresh directory. Its dependency tree matched the candidate used for the 12 passing frontend tests and production build. The baseline and candidate produced the same seven output files byte for byte. Both builds showed the existing Vite chunk-size warning.

Headless Chrome exercised the dashboard, queue, evidence, metrics and settings against isolated, real FastAPI instances serving the production bundles. It verified queue search, transaction drawer open and close, and successful transaction, evidence, metrics, model, readiness and settings requests. In a separate disposable authenticated instance, the candidate signed in, scored a fictional transaction with the active model, displayed the persisted result in the queue and signed out. The live authenticated instance reported 40 API operations.

| Viewport | Compared screens | Changed pixels across the three pairs |
| --- | --- | ---: |
| Desktop, 1440 × 1000 | Dashboard, queue, metrics | 0 |
| Tablet, 820 × 1180 | Dashboard, queue, metrics | 0 |
| Mobile, 390 × 844 | Dashboard, queue, metrics | 0 |

The pixel comparison used Chrome 158.0.8127.91, the same device scale, language and UTC timezone for both builds. Screenshots and the machine-readable comparison were retained in the temporary review directory. The browser requested a favicon that both builds return as 404.

## Backend regression validation

All **202 backend tests passed in 274.96 seconds**, with zero failures, errors or skips. The suite used disposable SQLite and PostgreSQL, real Redis instances and a rebuilt Linux Celery worker. It verified concurrent scoring and evidence writes, atomic rollback, schema migrations, authorization and session controls, service scopes, webhook replay, job redelivery and restart, independent investigation review, and audit and evidence integrity. The machine learning tests verified chronological splits and duplicate grouping, isolated calibration and thresholds, feature consistency, and failure handling for an incompatible model. Operational tests verified bounded readiness and telemetry redaction. The OpenAPI regression test matched all 40 operations and checked the established schema fingerprints.

The frontend remediation reran the same backend suite with the accepted Python versions and disposable services. All **202 tests passed in 221.12 seconds**, with zero failures, errors or skips. The OpenAPI compatibility test again preserved the 40 application operations.

## Private staging rehearsal

The fresh Compose project bound host ports to loopback and used new volumes and two fictional test identities. SQLite backups used a temporary file, and PostgreSQL backup and restore used separate disposable databases. Independent preflight checked the rehearsal identity before writing data. The initial startup verified the live API contract and stopped when the host harness was still installing. The complete rehearsal ran in a new project after its imports were available. Services stopped after the checks.

| Check | Result |
| --- | --- |
| Live API compatibility | 40 application operations. The original route fingerprint matched `bc2e353527340f947ab5d70606a855d856a1e2740a318bb9f0fab1aa8c104436`. Private operations routes were absent from public OpenAPI. |
| Durable job recovery | A pending batch survived API, worker and dispatcher restarts. The recovered job and the transaction retry returned the same committed score. |
| Webhook replay | The first signed event was processed once. Its validated replay preserved the same committed score. |
| PostgreSQL outage | The API remained live, readiness returned 503, and the accepted job and score were available when the service recovered. |
| Quota Redis outage | Ingestion and readiness returned 503 while quota Redis was unavailable, then recovered. |
| Observability | Prometheus scraped, Grafana had all seven dashboards, and Tempo returned the joined request, publication and worker trace. Stopping the collector left scoring and readiness available. |
| SQLite restore | Schema v8, integrity and foreign keys passed. The restored snapshot held committed WAL state and excluded the uncommitted checkpoint change. |
| PostgreSQL restore | Revision `0005_cases`. Ordered row hashes matched across ten tables, including the transaction, draft, case, evidence, reviews and 11 audit events. The separate custom archive was 59,467 bytes. |

The private image contained pip 26.3, setuptools 84.2.1 and certifi 2026.11.20. LightGBM 4.7.0 and scikit-learn 1.9.0 still loaded the approved model. The in-image model, metadata and metrics JSON matched the workspace hashes. The rehearsal exercised recovery and data integrity using Phase 10's established checks. Production capacity, external TLS, retention settings and live evidence-provider behavior remain release gates. CI was checked locally and has no remote run for this review.

## Preservation checks

Before the dependency exception, all 39 tracked frontend files matched the Phase 10 SHA-256 `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD` and Git tree `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54`. The combined checksum hashes UTF-8 text containing one uppercase SHA-256 digest, two spaces, and repository-relative path per line, joined with LF in `git ls-files` order.

After remediation, the tracked frontend aggregate is `4DBD92754E852127F7192B0D67C6F97DF36544DA0226651CF2F46515C78FB2BD`. Before-and-after SHA-256 inventories covered all 34,272 frontend files on disk, including ignored files and the existing local installation. The inventories found no additions or deletions. Only `frontend/package.json` and `frontend/package-lock.json` differed. All 37 other tracked frontend files and 34,270 other on-disk frontend files matched byte for byte. The 122 pre-existing edited paths outside this report matched their starting hashes. The model, metadata, dataset, published metrics, root Dockerfile and Render configuration also matched their starting hashes.

| Protected file | Verified SHA-256 |
| --- | --- |
| Active LightGBM model | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active model metadata | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy model | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Source dataset | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| Published metrics JSON | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| Published metrics Markdown | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |
| Render configuration | `E6341A602624ECC5D62472E406752812E4BCF055C8532907F98B944E2A9F64BD` |

## Release recommendation

Accept the scoped frontend remediation for release review. Both reported high-severity findings cleared in the full audit, and the production dependency audit is clean. The two remaining moderate findings are in development-only browser mock tooling. Keep any browser mock test server private and track the same-major Vitest patch separately. Production release still requires explicit approval and the previously identified infrastructure checks.

## Reproduction and Git staging

**Working directory** `C:\Sentinel` in PowerShell. The bootstrap is idempotent for an existing virtual environment. The [production runbook](production-runbook.md) gives the isolated infrastructure commands.

```powershell
.\.venv\Scripts\python.exe -m pip --isolated --disable-pip-version-check install --only-binary=:all: --require-hashes --no-deps -r backend\requirements-bootstrap.txt
.\.venv\Scripts\python.exe -m pip check
git status --porcelain=v1 --untracked-files=all
git diff --check
git diff HEAD -- frontend render.yaml docs/metrics.json docs/metrics.md
```

Stage the approved Phase 5–10 work in coherent groups first, since four of the release review paths build on that work. The security change covers `backend/requirements-bootstrap.txt`, `backend/requirements.txt`, `Dockerfile.worker` and `.github/workflows/ci.yml`. Its documentation covers `README.md`, `docs/production-runbook.md` and this report. Review overlapping hunks with `git diff` or `git add -p`, then check the staged list and `git diff --cached --check` before creating a commit. Keep local model files, database files, secrets, load fixtures, backup archives and scratch audit output outside Git.

The frontend dependency exception covers `frontend/package.json`, `frontend/package-lock.json` and the corresponding report update. Review those hunks together when staging is authorized. The verification left the Git index and HEAD at their original state.
