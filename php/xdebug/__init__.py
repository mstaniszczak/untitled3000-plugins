"""The Xdebug debug adapter of the PHP pack: a DBGp (Xdebug) to DAP (editor) bridge.

It runs as a process of its own (``python xdebug_bridge.py``, the interpreter the pack's
``${python}`` placeholder names) and uses only the standard library. Modules:

* :mod:`.dbgp` - the protocol of Xdebug: packets, command lines, values;
* :mod:`.paths` - ``file://`` URIs, path mappings and the folders a frame may open;
* :mod:`.dap` - the editor's side: ``Content-Length`` framed JSON on stdin / stdout;
* :mod:`.procs` - starting PHP (no console window, ended with the session);
* :mod:`.bridge` - the adapter itself.
"""
