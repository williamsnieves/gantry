# Diagrams

Two pictures of how Gantry works. Each one is a standalone HTML page: download it and open it in a browser to zoom, search, switch to the dark theme and follow each box to the code it was drawn from. The images below are captures of those pages.

## The parts around the agent

Who calls whom: the person, the agent session, the hook, `review.py`, the gates, `check.py`, `route.py`, the software pack, and what stays written.

![The parts around the agent that builds software](gantry-parts.png)

Page: [gantry-parts.html](gantry-parts.html). Source: [gantry-parts.architecture.json](gantry-parts.architecture.json).

## The path of a change

The steps from a request to a pull request, in one lane per actor, with the fix loop and the point where a person reads the conditions and accepts risks. The `DIRECT` lane (build with no specification) is described in a card under the diagram, not drawn as an arrow.

![The path of a change, from the request to the pull request](gantry-change-path.png)

Page: [gantry-change-path.html](gantry-change-path.html). Source: [gantry-change-path.workflow.json](gantry-change-path.workflow.json).

## What they leave out

`spec.py`, `scan.py`, `mutate.py`, `refactor.py` and `live.py`, the adapters for the runtimes other than Claude Code, and the method skills the gates read.

## Keeping them true

The diagrams were drawn from commit `52ac8ca`, and every box links to lines of that commit, so they describe that version and nothing checks them against a later one. After a change to the parts they show, edit the `.json` source and build the page again with [Archify](https://github.com/tt-a1i/archify):

```bash
node <archify>/bin/archify.mjs finalize architecture docs/diagrams/gantry-parts.architecture.json docs/diagrams/gantry-parts.html --repo-root . --quality showcase
node <archify>/bin/archify.mjs finalize workflow docs/diagrams/gantry-change-path.workflow.json docs/diagrams/gantry-change-path.html --repo-root . --quality showcase
```

Archify writes a `*.delivery.json` receipt next to each page; it holds paths of the machine it ran on and is not kept here.
