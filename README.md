# GitHub Contribution Aggregator

Combines the last year of contribution calendars from **injamul3798** and **injamul01-rf** into one heatmap. The image is meant for the personal profile README. GitHub's own contribution graph on each account stays unchanged.

<!-- COMBINED_CONTRIBUTIONS:START -->
**Combined GitHub Contributions**

- Personal contributions: 221 (includes private counts)
- Professional contributions: 442 (includes private counts)
- Combined contributions: 663
- Active days: 171
- Current streak: 4 days
- Longest streak: 13 days

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/contributions-dark.svg" />
  <img alt="Combined GitHub contribution graph" src="assets/contributions-light.svg" width="100%" />
</picture>
<!-- COMBINED_CONTRIBUTIONS:END -->

## What this does

GitHub has no way to merge two accounts into the native contribution graph. This project reads each account's official contribution calendar, adds the days together, and writes a graph you can embed on the personal profile.

The personal profile page shows that graph at the top, in the README of `injamul3798/injamul3798`. Under it, GitHub still draws the normal graph for the personal account only.

The aggregator stores dates and counts. It does not read repository names, source code, or commit messages, and it does not change either account's history.

## Accounts

| Profile | Username | What the calendar included on 17 Dec 2026 |
| --- | --- | --- |
| Personal | `injamul3798` | 221 contributions, including 43 private counts |
| Professional | `injamul01-rf` | 442 contributions, including 428 private counts |

Those private counts are already inside the calendar totals. They are not added a second time. The earlier reference figures of 226 and 560 do not match this API window, so the graph uses the live calendar values.

Both profiles are already sharing private contribution counts. One personal token can read both visible calendars. A second token from `injamul01-rf` is needed only if that profile later hides private contributions and you still want those hidden days.

## Configure usernames

Usernames live in `config.json`. Add another account by appending an object. No Python changes are required.

```json
{
  "username": "another-account",
  "label": "Another",
  "token_env": "CONTRIBUTIONS_TOKEN_ANOTHER"
}
```

`token_env` is the environment variable that holds that account's own token. If the variable is empty, the script uses `CONTRIBUTIONS_TOKEN`, then `GITHUB_TOKEN`.

## Create the token

Create the token on the **personal** account, `injamul3798`.

1. Open GitHub **Settings → Developer settings → Personal access tokens → Tokens (classic)**.
2. Generate a new classic token.
3. Enable only the **`read:user`** scope. Do not enable `repo`.
4. Copy the token into a local `.env` file or into a GitHub Actions secret. Do not commit it and do not paste it into chat.

```powershell
copy .env.example .env
```

`.env` should contain:

```text
CONTRIBUTIONS_TOKEN=the-token-you-just-created
CONTRIBUTIONS_TOKEN_PROFESSIONAL=
```

Leave the professional value empty unless you have decided to authorize a separate `read:user` token from `injamul01-rf`.

## Run locally

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
python -m scripts.main
```

The command writes:

- `assets/contributions-light.svg`
- `assets/contributions-dark.svg`
- the totals between the markers in this README

If GitHub cannot be reached, the script exits without replacing those files.

## GitHub Actions

The update workflow runs every day at 00:15 UTC and can also be started with **Run workflow**.

Repository secrets, under **Settings → Secrets and variables → Actions**:

| Secret | Required | Value |
| --- | --- | --- |
| `CONTRIBUTIONS_TOKEN` | Yes, for private counts | Classic `read:user` token from `injamul3798` |
| `CONTRIBUTIONS_TOKEN_PROFESSIONAL` | No | Classic `read:user` token from `injamul01-rf`, only if you explicitly want hidden private counts |

If `CONTRIBUTIONS_TOKEN` is missing, the workflow falls back to the built-in `GITHUB_TOKEN`. That token can read calendars that are already visible, including private counts a profile has chosen to show.

The workflow commits as `github-actions[bot]`. That identity is separate from your account, so the daily update does not add a square to your native graph. The workflow has only `contents: write`, and it does not run on push, so the bot commit does not start another update.

## Show it on the personal profile

The profile repository already exists: [injamul3798/injamul3798](https://github.com/injamul3798/injamul3798), on branch `master`. Keep the current README. Paste this block near the top, after the intro:

```markdown
### Combined GitHub Contributions

This graph adds my personal and professional GitHub accounts. The contribution counter GitHub shows on this profile stays the personal account only.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/injamul3798/github-contribution-aggregator/main/assets/contributions-dark.svg" />
  <img alt="Combined GitHub contributions from personal and professional accounts" src="https://raw.githubusercontent.com/injamul3798/github-contribution-aggregator/main/assets/contributions-light.svg" width="100%" />
</picture>
```

Use these steps:

1. Create a public repository named `github-contribution-aggregator` on `injamul3798`.
2. Push this project to its `main` branch.
3. Add the `CONTRIBUTIONS_TOKEN` secret.
4. Run the **Update contributions** workflow once.
5. Paste the block above into the profile README on `master`.

The profile README points at the image, so the numbers stay current when the SVG changes. The native graph is not edited.

To host the files inside the profile repository instead, copy this project into `injamul3798/injamul3798` and change the image paths to `assets/contributions-light.svg` and `assets/contributions-dark.svg`. The profile's default branch is `master`, so the raw URL must use `master` rather than `main`.

## Limits

- One GraphQL request can cover at most one year. The graph uses the same trailing year for every account.
- Hidden private contributions are omitted. A failed or forbidden response is never stored as zero, and the last successful SVG stays in place.
- Private counts that a profile has chosen to show are already included in each day's total.
- An organization that uses SAML SSO still exposes only the anonymized counts from the contribution calendar. This project does not request repository access and does not bypass SSO.
- The native contribution total on the personal profile does not become the sum of both accounts. The sum appears only in this graph.
