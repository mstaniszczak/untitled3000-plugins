"""lintkit: show what a project's own linter finds as problems (shared by the language packs:
ESLint in ``javascript``, Stylelint in ``css``).

The source of truth is ``shared/lintkit/`` in the plugins repository; every pack that uses it
ships an identical copy as its subpackage ``<plugin>/lintkit/`` (a plugin is installed on its
own, so it cannot import another folder). ``tools/sync_formatkit.py`` writes the copies.

* ``linter.py``: what a linter is, the settings, finding the program, one bounded run;
* ``locate.py``: a line and a column of a report as offsets of the text;
* ``process.py``: starting the program and ending its process tree;
* ``checker.py``: the layer that talks to the editor.
"""
