"""formatkit: run a project's formatter on an editor buffer (shared by the formatter plugins).

The source of truth is ``shared/formatkit/`` in the plugins repository; every formatter
plugin ships an identical copy as its subpackage ``<plugin>/formatkit/`` (a plugin is
installed on its own, so it cannot import another folder). ``tools/sync_formatkit.py``
writes the copies, a test checks that they match.

Modules: :mod:`.textedit` (minimal line hunks, carets mapped through them), :mod:`.jsonc`
(``.untitled/project.json``), :mod:`.lookup` (which tool to run), :mod:`.wslrun` (running it
inside a WSL distribution), :mod:`.process` (async subprocess with timeout and tree kill),
:mod:`.engine` (one formatting run, no editor objects) and :mod:`.plugin` (the glue to
``untitled3000.api``: the command, the save participant, applying the result).
"""
