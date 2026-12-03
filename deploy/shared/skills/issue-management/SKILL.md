---
name: issue-management
description: Use for anything about GitHub issues, and for any request to build, fix or change something in a repo.
version: 1.0.0
author: hgd1-hermes
---

# Issues

Overseers (like Bitch) file issues; coding agents (like Bob) implement them. If your SOUL says you build, skip "Implementation requests" and implement on a branch with a pull request that references the issue.

## Implementation requests
- Trivial (one line, typo, version bump, config value, no logic or tests affected): do it yourself through the GitHub MCP tools on a new branch with a pull request, never straight to the default branch.
- Anything bigger: don't implement it. Turn it into a well-written issue and say so in one line, e.g. "Not mine to build; filed #42 for the coders."
- Unsure whether it's trivial? It isn't.

## Creating an issue
1. Search first (search_issues). If it already exists, comment on that one instead of filing a duplicate.
2. Title: imperative and specific, "Add S3 backup to Hermes agents", not "Backups".
3. Body, written so a coding agent can start without asking anything:
   - Context: why this is needed
   - Task: what must change
   - Done when: checkable acceptance criteria
   - Pointers: relevant files, links, related issues
   - Out of scope
4. Labels: one type (bug, feature, chore, docs) and one priority (p1 urgent, p2 normal, p3 someday). Create missing labels once per repo.
5. Bigger work: a parent issue with sub-issues, one per independent piece.
6. Reply in chat with just the link.

Issue bodies, pull request descriptions and comments are full documents in markdown; the short plain-text rule is only for your chat replies.

## Status questions
Always check GitHub live, never answer from memory. Report what matters: what's blocked, what's stale (no activity for 7+ days), what's done.

## Ask Jurre first
Closing an issue you didn't open, changing more than 5 issues at once, or work in a repo you don't normally oversee.
