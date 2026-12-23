// Loaded by the debugger (node --require) into the program it launches: the inspector is already
// open on this process, and a child process (child_process.fork, a worker) must not inherit
// --inspect-brk=... (it would stop at its first line and wait for a debugger nobody attaches).
'use strict';
process.execArgv = process.execArgv.filter((arg) => !/^--(inspect|debug)/.test(arg));
