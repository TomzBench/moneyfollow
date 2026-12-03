# Roadmap

Direction for moneyfollow. Nothing here is built yet; the order is the intended
order of work.

## Where it stands

- One input: the official X filtered stream, with a timeline catch-up after
  downtime.
- One output: a single Discord webhook.
- Accounts are added and removed through the web UI or the API and persist in
  SQLite, as does every alert.

## 1. Flexible outputs

Make "where alerts go" configuration instead of code.

- Replace the Discord-only notifier with
  [Apprise](https://github.com/caronc/apprise), which addresses each
  destination by URL (Discord, Telegram, Slack and many others) and accepts
  custom plugins.
- Store destinations in the database and manage them in the UI next to
  accounts, with a test button per destination.
- Keep the outbox behaviour: an alert is queued once and retried until each
  destination accepts it. This means tracking delivery per destination, not per
  alert.
- Later, if needed: routing rules, so a given source can go to a subset of
  destinations.

Open question: confirm the destinations we care about (ntfy in particular) are
on Apprise's supported list before committing to it.

## 2. Feed output

Serve the alert history as an Atom feed (`/feed.xml`), so any feed reader or
feed-driven tool can consume moneyfollow without a dedicated integration.

## 3. More inputs, blended into the same outputs

Follow things that are not on X and deliver them through the same outbox.

- Introduce a source interface: a source produces items, and everything after
  that (dedupe, outbox, delivery) is shared. The X stream becomes the first
  source.
- Add a polled RSS/Atom source. That covers blogs, release feeds, YouTube
  channels and newsletters directly, and anything
  [RSSHub](https://docs.rsshub.app/) can turn into a feed.
- Generalise the stored alert from "tweet" to "item": source, author, title,
  text, link, published time, and an id that is unique per source.
- The UI lists sources of every kind together; adding one means picking a kind
  and giving a handle or a URL.

Unlike X, polled feeds cost nothing to read, so per-source poll intervals are
the only tuning needed.

## Not planned

- **No unofficial X access.** No RSSHub Twitter routes, session cookies or
  scraping as a fallback for the X API. If the official API is unavailable, X
  alerts pause and catch up when it returns.
- **No public hosting.** The UI has no authentication and binds to localhost.
  Exposing it would need a login first.

## Housekeeping

- Rename the working directory to `moneyfollow` and update the paths in
  `systemd/moneyfollow.service`.
- Install the systemd user service once the feature set settles.
- Add CI mirroring the local checks (ruff, mypy, pyright, pytest with
  coverage), and raise coverage on the HTTP clients, which are currently only
  exercised against the live services.
