"""AI Radar: what is new in AI / deep learning — papers (arXiv, Hugging Face Daily Papers), models and datasets
(Hugging Face trending), tools (GitHub releases, new repositories), lab and engineering blogs, and the community
(Hacker News) — fetched on a schedule (off by default) or on demand, with a daily and a weekly digest written by a
model for the user's interests, the topics of each day (what is new, rising, fading) and discussions with the agent.

Folder layout (settings `data_dir`, default <state_dir>/radar):
  items/<YYYY-MM-DD>.json            the items first seen that day (UTC+offset day of the fetch)
  seen.json                          {item id: the day it was first seen}
  digests/daily/<YYYY-MM-DD>.md      the day's digest (+ .json: topics, top items, when made)
  digests/weekly/<YYYY-MM-DD>.md     the digest of the week starting that Monday (+ .json)
"""
