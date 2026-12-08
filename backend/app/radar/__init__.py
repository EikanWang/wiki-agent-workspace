"""AI Radar: what is new in AI / deep learning — papers (arXiv, Hugging Face Daily Papers), models and datasets
(Hugging Face trending), tools (GitHub releases, new repositories), lab and engineering blogs, and the community
(Hacker News) — fetched on a schedule (off by default) or on demand, with a daily digest of only what is new (judged
against every earlier day, as Repo Insights judges it), reports of a week / month / quarter / year or any dates (the
technical trends and creative ideas), the topics of each day (new, rising, fading) and discussions with the agent.

Folder layout (settings `data_dir`, default <state_dir>/radar):
  items/<YYYY-MM-DD>.json            the items first seen that day (UTC+offset day of the fetch)
  seen.json                          {item id: the day it was first seen}
  digests/daily/<YYYY-MM-DD>.md      the day's digest (+ .json: topics, top items, when made)
  digests/weekly/<YYYY-MM-DD>.md     the digest of a week (made before the reports; still shown)
  terms/<YYYY-MM-DD>.json            what that day's digest is about (the registry of what is known)
  reports/<id>.md                    a report of a period (+ .json: period, focus, status, new things)

People (the owner's private monitoring of people, `people.py`) keep their items apart, in <state_dir>/radar-people.
"""
