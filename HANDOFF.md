# Handoff: PumpGrok fork (lkntfnd)

For the next agent or engineer taking over this fork. Read it fully before changing code; it
records what was built, how this repo wants work delivered, and what is still open.

- Working repo: `lkntfnd/PumpGrok` (public fork of `swcstudiospace/PumpGrok`). All work lands here.
- Backup: `lkntfnd/naPumpe` (private). A snapshot only; it is not kept in sync (see Open items).
- State at handoff: `main` at merge of #5, with the dev-wallet forensics stack (#2 to #5) merged.
- Mode: paper only. Live trading cannot engage in this release (see Real money).

## 1. What was added on this fork

A dev-wallet scout for pump.fun launches, a measurement loop for its rules, and an offline
dashboard. Everything is read-only: nothing here signs, sends or holds keys.

### Forensics package (`src/pumpgrok/tools/safety/forensics/`, seat bot-05-rug)

| Module | Role |
|---|---|
| `extract.py` | jsonParsed tx to SOL transfers and decoded pump events; launches; first funder (ignores transfers under 0.01 SOL) |
| `source.py` | Standard RPC reads; failed reads degrade to BLIND and are never cached; bounded LRU caches; funders with 300+ txs typed `busy` |
| `analyzer.py` | `gather_evidence`: prior launches, 2-hop funding chain, early buyers anchored on the mint's create tx |
| `rules.py` | Five hard kills plus a weighted 0 to 100 trust score; verdict `KILL > BLIND > LOW_TRUST / PASS` |
| `helius.py` | Keyed Helius RPC URL built in memory; paid plan adds Wallet API `funded-by` (exchange labels), 403 falls back to RPC |
| `runner.py`, `book.py` | 30 s Clock-driven budget, 120 s report reuse, auto-flags creators who dumped; corrupt book fails closed |
| `checks.py` | Maps a report onto score_report rows SAFE-8 (`deployer_history`) and `bundler_cluster` |
| `analytics.py` | Decision-time snapshots, outcome labels (RUG by dev or by linked cluster, GRADUATED, DIED), efficacy metrics |
| `options.py` | `ForensicsOptions` protocol, so this seat never imports `pumpgrok.config` |

Hard kills: `PRIOR_DUMP` (dev sold 80%+ of a 2%+ stake within 30 min on an earlier launch),
`SERIAL_LAUNCHER` (3+ launches in 30 days, 66%+ never graduated), `RUGGER_LINK` (dev, funder or
funder's funder flagged), `BUNDLED_LAUNCH` (dev plus linked early buyers hold 15%+),
`DEV_SELLING_NOW` (dev sold 50%+ of the current stake). A forensics kill sets `hard_veto` and
forces `safety.score_report` to KILL. The reference for seats is `skills/safety-scoring/SKILL.md`.

### Other pieces

| Path | Seat | Role |
|---|---|---|
| `src/pumpgrok/reporting/dashboard.py`, `dashboard_page.py` | bot-09-journal | Offline HTML: paper equity, drawdown, trades, rule efficacy |
| `src/pumpgrok/reporting/forensics_ops.py` | bot-09-journal | Jobs behind the CLI verbs (CLI may not import `pumpgrok.tools`) |
| `src/pumpgrok/config/sections/forensics.py` | bot-02-risk | `forensics` settings section, opt-in, keyless https URLs |
| `src/pumpgrok/tools/__init__.py` | bot-02-risk | Builds the runner for score_report outside replay |
| `src/pumpgrok/cli/forensics_verbs.py` | bot-02-risk | `dashboard`, `forensics label`, `forensics flag`, `forensics status` |

## 2. Setup and daily commands

```bash
uv sync --frozen --group dev                       # Python 3.12, locked deps
make lint && make typecheck                        # ruff, mypy --strict
uv run pytest                                      # full suite, about 12 minutes
uv run pytest tests/tools/safety tests/reporting   # forensics and dashboard, seconds
./scripts/check.sh                                 # repo consistency linter
```

Forensics settings (environment only, never TOML):

```bash
PUMPGROK_FORENSICS__ENABLED=true
PUMPGROK_FORENSICS__HELIUS_API_KEY=<key>     # the key alone, never a URL with the key in it
# PUMPGROK_FORENSICS__HELIUS_PLAN=paid       # optional: funded-by lookup with exchange labels
PUMPGROK_FORENSICS__PASS_SCORE=60
```

Operator verbs:

```bash
uv run pumpgrok forensics status             # config and log counts; never prints the key
uv run pumpgrok forensics flag <wallet>      # seed a known rugger or funder (on-curve keys only)
uv run pumpgrok forensics label              # label snapshots older than 24 h
uv run pumpgrok dashboard                    # writes var/dashboard.html
uv run pumpgrok run --mode paper --once --replay tests/fixtures/replay/smoke
```

Free Helius gives standard RPC at about 10 req/s; `getTransactionsForAddress` and Wallet API
`funded-by` need the paid Developer plan. The scout works on either; creators with more than 300
transactions read as BLIND on the free path.

## 3. How this repo wants work delivered

These are enforced by CI (`.github/workflows/gates.yml`) and were learned the hard way here.

1. **One seat per branch.** Name branches `bot-0N-<seat>/<topic>`. G-1 fails if a branch touches a
   path another seat owns (`ownership.yaml`, last match wins). Split cross-seat work into stacked
   PRs; find an owner with `ci/gates/check_ownership.py` (`resolve_owner`).
2. **A receipt per PR.** `.receipts/<bot>/v4-p*.json`; only the `v4-p*` name form is tracked by
   `.gitignore`. Record real command exit codes and output tails, claims tied to command indexes,
   `unverified` items, and a `rollback_plan` that states data implications (G-5 checks wording).
3. **Never write `approved_by` yourself.** It is the human owner's sign-off. An automated safety
   check blocked the previous agent from writing it even when quoting the owner; do not work around
   that. On merged PRs #2 to #5 the receipts carry no `approved_by`: the owner told the agent to merge
   without waiting ("you have all the permissions for the development process, so you don't need to
   wait for my approval"), and the merge commits record that.
4. **Run the gates locally before pushing:**
   `python3 -P ci/gates/check_ownership.py --bot <bot> --base origin/main`,
   `check_receipt.py --receipt <path> --bot <bot> --strict`, `check_secrets.py`, `check_contracts.py`,
   `check_rollback.py`, `check_desk_integrity.py --repo .`.
5. **Repo invariants the tests guard:** time only from the injected `Clock` (no `asyncio.timeout`),
   `Decimal` for ratios, integer lamports for money, CLI never imports `pumpgrok.tools`, the pinned
   settings field order in `tests/config/test_settings_surface_characterization.py` (append only),
   `.env.example` holds placeholders only, `pumpgrok run --mode live` must keep exiting 3.
6. **No force-push** to published branches; merge the base forward instead of rebasing.

## 4. Open items, in priority order

1. **Forensics is not on the automated decision path yet.** `safety.score_report` is a registry
   tool for seats; the live-paper path (`run --record`, `supervisor/live_paper.py`) decides with
   strategies and the paper adapter and never calls it. So enabling forensics alone records no
   snapshots. Next step: feed a forensics verdict into `risk/entry_checks.py` (`MintFacts`,
   `EntryChecks.check`), which already runs fail-closed before every BUY: KILL refuses, and a
   missing verdict refuses while forensics is enabled. The async scan must run before the pure check
   (prefetch per new mint in the datafeed or supervisor), inside the 30 s budget.
2. **CI tests on the fork.** The owner enabled the `ci` workflow on 2026-11-30 (forks disable
   scheduled workflows by default). Confirm the `check` job is green on `main`; the security jobs
   already are.
3. **Rule thresholds are untuned.** After real snapshots exist, read the pass-score sweep and
   per-rule hits in `pumpgrok dashboard` and adjust `ForensicsThresholds` and `pass_score`.
4. **Pump event layouts are `ASSUMED` upstream** (`EVENT_DECODE_STATUS` in
   `tools/onchain/pump_events.py`); forensics inherits that until a probe verifies them.
5. **Supply-chain risk in `SETUP.md`:** its clone URL and `curl` fallback point at a placeholder
   GitHub organisation, as do the marketplace manifests. Point them at `lkntfnd/PumpGrok` pinned to a
   commit before any agent runs the setup flow.
6. **Helius key hygiene:** a key was pasted into chat on 2026-11-29. Rotate it and keep only the new
   key in the environment.
7. **Backup drift:** `naPumpe` holds the pre-forensics snapshot plus two open PRs (#1 restores files a
   Finder copy dropped; #2 is an early forensics version). It also lacks `.planning/` and `.receipts/`,
   which makes 7 amendment tests fail there and makes SAFE-4/SAFE-8 BLIND force KILL. Treat it as a
   cold backup; mirror the fork's `main` into it as a branch when the owner asks.

## 5. Real money

The owner wants to trade with real money. Where the code stands:

- `docs/runbooks/go_live.md` lists nine live-gate preconditions. In this release three can never
  hold (no confirmation verifier, no registered live adapter, halt and breaker state not readable),
  so `pumpgrok run --mode live` refuses with exit 3. Upstream added an unregistered live adapter in
  #173; registering it is a deliberate, human-armed change, not a config flip.
- Two more preconditions need history: 14 UTC days of paper ledger events, and 50+ closed paper
  trades with profit factor 1.2+ and drawdown 15% or less.
- The Helius key reads chain data only; it cannot sign or send. Live orders need a funded wallet
  keypair held by the signer service (`docs/runbooks/signer.md`) and the human confirmation record.
- The desk trades pump.fun bonding curves only (`PlatformSettings.venue`). Other launchpads or apps
  (for example FOMO) have no adapter here.
- Path that respects the repo's safety model: wire forensics into entry checks (item 1), run
  live-data paper for 14+ days, check the dashboard and the go-live thresholds, then follow
  `go_live.md` with the owner arming it personally. Do not bypass or weaken the gate.

## 6. Where to look

- Codebase map and conventions: `CLAUDE.md`
- Seat prompts and tool skills: `agents/`, `skills/`
- Gates: `docs/quality-gates.md`, `ci/gates/`
- Safety: `SECURITY.md`, `docs/SAFETY_INVARIANTS.md`, `docs/RISK_POLICY.md`
- Merged work: fork PRs #2 (forensics), #3 (dashboard), #4 (settings, wiring, CLI), #5 (cluster labels)
