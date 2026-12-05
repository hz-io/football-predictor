# Automatic Finished-Match Result Refresh

## Design

- Full data enrichment remains on the six-hour schedule in `.github/workflows/sync-data.yml`.
- A separate result-only workflow polls every ten minutes using one Football-Data.org global `/matches` request per run.
- Result-only mode updates only fixtures already present in `data.json`; it does not rebuild standings, team form, injuries, H2H, or expected lineups.
- A fixture is marked `FINISHED` only when the provider supplies both full-time goal values.
- Existing pre-match `prediction` snapshots are preserved. `predictionHistory` is graded against the provider-confirmed final score.
- Repeated polls do not change `gradedAt` for an unchanged grade and do not create a commit when there is no new result.
- The website is redeployed only when `data.json` actually changes.

## API usage

The ten-minute poll uses one Football-Data.org request per run and does not call API-Football. Full enrichment (including API-Football) remains on the six-hour schedule with the existing per-run request budget.

## Activation requirement

GitHub scheduled workflows run from the repository's default branch. These workflow changes are prepared on `upgrade/match-analysis-v1`; the ten-minute schedule becomes active only after the pull request is reviewed and merged into `main`. No changes are made directly to `main`.

## Verification

Run the result refresh unit tests with:

```bash
python -m unittest discover -s tests -v
```

The tests cover final-score application, frozen predictions, unknown fixture rejection, incomplete final scores, and idempotent grading.
