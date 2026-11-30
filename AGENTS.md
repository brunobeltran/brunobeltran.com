# Working on brunobeltran.com

## Foundational Principles

### Tiers of sacredness of work

Human work is sacred. Agents can quickly write and rewrite code ad-nauseum, but design,
high-level architecture, and readability of documentation must be left for humans to
verify. Because humans work much more slowly than agents, great care should be taken to
avoid wasting human time, or throwing away human work, or making humans review things
when they are not ready due to other issues.

Code that has gotten signoff from (empty context) agents running models from at least
two (ideally three) model providers (e.g., Anthropic, Google, OpenAI, DeepSeek, etc.) is
the next-highest tier.

All other code and docs should be considered "slop" unless otherwise indicated by the
user.

### MOST IMPORTANTLY, NEVER THROW AWAY HUMAN WORK

We _never_ discard work that has been manually done by a human. Avoid `git reset --hard`
and other commands that discard current work state (in case a human is actively working
in a worktree). We do intentionally share worktrees with humans for maximum efficiency
of work, so being careful here is the best way to get all those benefits without causing
pain.

You will often get instructions to make changes that will overwrite hand-written
docstrings, hand-written design docs, etc.---never do this without explicitly
re-verifying it with the user, and even then still do not go ahead unless you can prove
the version they wrote is committed and can be rolled back to.

Humans will often make changes to code as a "guide" for what pattern to use throughout
the codebase---of course in these cases you are free to clobber the literal lines they
edited so long as you understand and follow the pattern they are trying to convey.

## Inter-agent and human orchestration

In order to correctly track "tiers of sacredness" while working in environments with
many subagents, we must track (typically at single-docstring-level granularity, but
sometimes for long docstrings even at paragraph-level granularity) which docs have
recieved human review/rewrite/signoff.

These instructions establish inter-agent and agent-human communication protocol for
establishing which ranges have what level of review. We will build up these rules over
time, so if you encounter a situation that seems to not follow the principles above,
please flag it so we can improve the rules to make them easier to not get wrong.

- Docstrings will be marked as:

  ```python
  """ # reviewed: human
  Some multi-line.

  Docstring.
  """
  ```

  Of course, human trumps all other reviews, but that doesn't mean we don't sometimes do
  multiple ones, so any combination of review sources can be tagged. The syntax should
  be `provider[model]`, so for example:

  ```python
  """ # reviewed: google[carbon] anthropic[Opus 5.5] human openai[GPT-6-Astra]
  Some multi-line.

  Docstring.
  """
  ```

- _Very_ rarely, and only on very very long docstrings, we will use the same review
  marker, but ranged, and as a rST comment, like:

  ```python
  """ # reviewed: google[carbon]
  Some much much longer multi-line.

  Docstring.

  .. reviewed: human

  With multiple.

  .. /reviewed

  Paragraphs.
  """
  ```

  These cannot be nested and the goal is to make the whole docstrings pass at human
  level "ASAP".

  Agents should never use this shortcut, they should review whole docstrings.

Note that "reviewed" does not mean a review was requested and comments addressed. It
means a fresh agent with no context did a review and signed off. The reviewer agent
should leave the tag, (not EVER the implementing agent).
