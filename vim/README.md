# Vim (`vim`)

![The Vim plugin in normal mode: a block caret in a Python file, COMMAND and the typed :%s command in the status bar](docs/images/overview.png)

Vim emulation for Untitled 3000: modes, motions, operators, text objects, registers, visual
modes (characterwise, linewise, block), search, the `:` command line with Ex commands,
marks, jumps, macros, key mappings and a vimrc, surround (`ys cs ds`) and commentary
(`gc`), `:make` / `:grep` with the quickfix list, insert-mode Ctrl keys, shell filters,
split commands and moving between tab groups, the system clipboard (`"+`), and what Vim
remembers between sessions.
Typing in insert mode stays the editor's own, so completion, auto-indent, brackets and
multi-caret keep working.

Needs Untitled 3000 **0.11.0** or later (the plugin declares `"api": 2`). On editors 0.5.0 to 0.10.x use
`vim/v0.5.1`, on 0.3.0 / 0.4.0 use `vim/v0.3.0`.

**First steps**: after installing (see [Install](#install)), every tab starts in normal
mode — a block caret and `NORMAL` in the status bar. Try `ciw`, `dd`, `p`, `/word`, `:w`;
`i` types, `Esc` goes back. **Vim: Toggle Emulation** switches it off and on. Windows, macOS
and Linux; nothing else to install. On Windows and Linux some Ctrl keys stay the editor's
until you hand them over (see *Ctrl keys* below).

## What works

- **Modes**: normal, insert, replace (`R`), visual (`v`), visual line (`V`), visual block
  (`Ctrl-V`; also `Ctrl-Q`). A block caret outside insert mode. The mode and the keys
  typed so far are shown in a status bar field of the plugin's own (`NORMAL  2d`,
  `-- VISUAL BLOCK --`, `recording @a`).
- **Motions** (with counts): `h j k l 0 ^ $ g_ | w W b B e E ge gE gg G f F t T ; , % { }
  H M L + - _`, arrows, Home / End, `'x` and `` `x `` (marks).
- **Operators**: `d c y > < = g~ gu gU g? gq gw !` with any motion or text object. Doubling
  works on lines (`dd 3>> gUU gqq`). `cw` acts as `ce`, and the exclusive-to-linewise rules
  follow Vim.
- **Text objects**: `iw aw iW aW i( a( ib i{ a{ iB i[ a[ i< a< i" a" i' a' i` a` ip ap is as
  it at` (`it` / `at`: the tag block around the cursor, `2it` the one around that).
- **Actions**: `x X D C s S Y p P gp gP J gJ r R ~ i a I A gi gI o O u Ctrl-R Ctrl-A
  Ctrl-X ZZ ZQ gv`, and `.` (with a new count; it also repeats the text an insert typed).
- **Registers**: `"`, `0`, `1`–`9`, `-`, `a`–`z` (`A`–`Z` append), `_`; blockwise registers
  from visual block.
- **System clipboard**: `"+` and `"*` (the same clipboard) yank to it and put from it, also
  in macros (`@+`) and `:pu +`.
  - Text another program copied is linewise when it ends with a line break, as in Vim. What
    Vim put there itself comes back as it was yanked (linewise, blockwise).
  - `:set clipboard=unnamedplus` (or `unnamed`, in the vimrc or the `vim.clipboard`
    setting): yanks, deletes and changes without a register go to the clipboard too, and
    `p` / `P` without a register put the clipboard's text. Named registers leave it alone.
  - When another program keeps the clipboard busy, the text stays in `"+` only.

  ![:registers after a yank with clipboard=unnamedplus: the "", "0 and "+ registers hold the line](docs/images/registers.png)
- **Visual**:
  - In visual and visual line mode: motions, `o`, and `iw` / `a(` … to extend. Commands on
    the selection: `d x y c s > < ~ u U J r p I A gq`.
  - In visual block mode: `d x y c s r ~ u U > < J I A $A D C p P`, with `o` / `O` for the
    corners.
  - `p` over a visual block puts a one-line text on every line of it, a block at its corner,
    lines below it. `P` in visual mode keeps the register; `p` puts the replaced text in it.
  - `I`, `A` and `c` type on the first line and repeat the text on the other lines at
    `<Esc>`. `A` pads short lines with spaces, `I` skips lines that do not reach the block.
- **Surround** (surround.vim):
  - `ys{motion}{target}` (`ysiw)`, `ys2w"`), `yss{target}` (the line's text), and `S{target}`
    in visual mode. A linewise motion or visual line mode puts the pair on lines of their
    own.
  - `cs{old}{new}` (`cs"'`, `cs)]`, `cst<div>`) and `ds{target}` (`ds(`, `dst`).
  - Targets: `( [ {` add a blank inside, `) ] }` (`b r B`) do not, `> a` are `<>`, `<tag
    attr>` (after `<` or `t`) wraps in a tag, any other character goes on both sides. For
    `cs` / `ds`, `t` is the nearest tag and an opening bracket also takes the blanks inside.
  - `.` repeats them.
- **Commentary** (commentary.vim): `gc{motion}`, `gcc`, `gcap`, `gc` in visual mode. Lines are
  commented out at their common indentation, or in again when they all are comments. The
  token comes from the editor's syntax (`#`, `//`, `--`, `<!-- -->` …) or the
  `vim.commentstring` setting.
- **Insert mode** (Ctrl keys; typing itself stays the editor's; on Windows and Linux
  `Ctrl-O D H R U Y` too keep the editor's shortcuts here until you hand them over, see
  *Ctrl keys* below):
  - `Ctrl-R {reg}` puts a register (`Ctrl-R +` the clipboard), `Ctrl-V {key}` a key as it is
    (`Ctrl-V Tab`). While they wait, the status bar shows `^R` / `^V`.
  - `Ctrl-O {command}` runs one normal-mode command (also `:`), then insert mode goes on.
    The status bar shows `-- (insert) --`.
  - `Ctrl-W` / `Ctrl-U` / `Ctrl-H` delete the word, the line's text, a character before the
    cursor; at a line start they join with the line above.
  - `Ctrl-T` / `Ctrl-D` indent / dedent the line, `Ctrl-E` / `Ctrl-Y` copy the character below
    / above, `Ctrl-A` types the last insert again.
- **Quickfix**:
  - `:make [args]` runs `'makeprg'` (`make`), `:grep pattern [files]` runs `'grepprg'`
    (`rg --vimgrep` when ripgrep is installed, else `grep -rn`), in the background in the
    project's folder (they stop after 10 minutes). The default programs are looked up on
    `PATH` (its absolute folders only) and run by their absolute paths, so `cmd.exe` cannot
    pick a `make.bat` or `grep.bat` from the project folder; when one is not installed,
    `:make` / `:grep` say `no make program found` / `no grep program found`. The output's
    `file:line:col: text` lines (compilers, linters, grep), `file(line,col): text` (MSVC)
    and Python tracebacks fill the list. `:grep`'s columns are read as byte offsets (what
    `rg --vimgrep` prints) and point at the right character in non-ASCII lines.
  - The list shows as diagnostics (squiggles, the gutter, **F8**, the Problems pane, which
    `:copen` / `:cwindow` open). `:make` / `:grep` go to the first entry (`!`: they do not;
    nor when you went to another tab while they ran: the status bar then says how many
    entries there are, `:cc` goes).
  - At most 8 MB of output is read and the list holds at most 10,000 entries; the status bar
    says when either cut it.
  - `'makeprg'`, `'grepprg'` and `vim.vimrc` come from your user settings, `:set` or your
    vimrc, never from a project's `.untitled/project.json`: a cloned repository cannot
    choose what `:make` runs. A project value is ignored (the status bar says so once).
    (Editor 0.6.0 also holds these settings back from an untrusted folder's settings.)
  - Which value wins: at startup the setting, then the vimrc's `set makeprg=…`; after that
    `:set` for the session. Changing `vim.makeprg` / `vim.grepprg` applies at once; changing
    it back to `""` restores the default (`make`, `rg` / `grep`). `:set mp&` also goes back
    to the default, `:set mp?` shows the value, and `:set mp=` empties it for the session
    (`:make` then reports `'makeprg' is empty`), as in Vim. A program you name yourself
    (`set mp=ninja`) is found by the shell; on Windows `cmd.exe` looks in the project
    folder first, so give its absolute path there.
  - `:cnext :cNext :cprevious :cfirst :crewind :clast :cc [N] :clist` walk and list it.

  ![:grep TODO: the matches in the Problems pane, the first one selected, "(1 of 2)" in the status bar](docs/images/quickfix.png)
- **Scrolling**: `zt zz zb`, `Ctrl-E Y D U F B`.
- **Search**: `/ ? n N * # g* g#`, which also work with operators (`d/foo<CR>`).
  - Vim patterns: `\< \> \( \) \| \{n,m} \{-} \v \V \c \C \zs \ze` and classes such as
    `\s \d \w`.
  - Search follows smartcase and wrapscan. Every match is highlighted until `:noh`.
  - While a pattern is typed, its match is highlighted. Up / Down browse the history.
- **Command line** `:` has its own status bar field.
  - Editing: `BS Ctrl-U Ctrl-W`, plus history and Tab completion.
  - Ranges: `% . $ N +N -N 'x '<,'> /pat/ ?pat? ;`.
- **Ex commands**:
  - Files and tabs: `:w :wa :q :wq :x :qa :wqa :e :enew :sav :bn :bp :b N :tabn :tabp`.
  - Editing: `:s (& && ~) :g :v :d :y :pu :m :t :co :> :< :j :sort [n i u !] :norm
    :norm! :center :left :right :N`.
  - `:s///c` shows each match and asks `replace with … (y/n/a/q/l/^E/^Y)?`. The answers are
    one undo step.
  - Information: `:reg :marks :jumps :changes`.
  - Marks: `:delm :k :mark`.
  - Other: `:noh :set :let mapleader`, `:u :red`, `:so file` (`:so %`).
  - Any editor command by its id, e.g. `:lsp.rename`.
- **Options** (`:set`): `ignorecase smartcase wrapscan hlsearch incsearch` (`no…`, `?`,
  `!`), `textwidth` (`:set tw=72`, used by `gq`; the default is 79), `clipboard`
  (`cb=unnamedplus`, `+=`, `-=`, `&`, `?`), `makeprg` / `grepprg` (`:set mp=cargo\ build`).
- **Marks**:
  - Kinds: `m{a-z}` marks belong to the buffer. `m{A-Z}` marks remember the file too:
    `'A` shows that tab, or opens the file again when it was closed.
  - Special marks: `'' . ^ [ ] < >`.
  - Marks move with edits, and a mark on a deleted line goes with it.
- **Jumps and changes**:
  - Jumps: `G gg / ? n N * # % { } H M L ' `` ` and `:N`.
  - `Ctrl-O` / `Ctrl-I` (`Tab`) walk the jumps across tabs and files.
  - `g;` / `g,` walk the changes.
- **Macros**:
  - Recording: `q{reg}` … `q`; `q{A-Z}` appends.
  - Running: `@{reg}`, `3@a`, `@@`, `@:`.
  - Text typed in insert or replace mode is recorded. The register holds Vim notation
    (`A;<Esc>j`), so `"ap`, edit, `"ayy` works.
  - A macro stops at a failing motion or search, as in Vim, so recursive macros end.
- **Shell**:
  - `:!cmd` shows the output: one short line in the status bar, more in a new tab.
  - `:{range}!cmd` and `!{motion}` (`!!`, `!ap`, `V…!`) filter lines through a command, e.g.
    `:%!sort`.
  - `:r !cmd` puts the output below the cursor line, `:r file` a file's text.
  - In a command, `%` is the current file and `!` the previous command.
  - Commands run in the background, in the file's folder (else the project's), and stop
    after 60 seconds. A filter replaces the lines only when the command succeeds and the
    lines did not change meanwhile.
- **Mappings**:
  - `:map :noremap :unmap :mapclear` and the `n`, `v` / `x` and `o` forms (`:nnoremap`,
    `:xmap`, `:ounmap` …), with `<Leader>` (`:let mapleader = ","`), `<silent>`,
    `<nowait>`, `<unique>`, `<Nop>` and key notation (`<CR> <Esc> <C-x> <Space> <lt>`).
  - `:map` and `:nmap x` list mappings. A key waits while a longer mapping may still
    follow.
  - `.` repeats what a mapping did, and macros record the keys as typed.
- **vimrc**: the file in the `vim.vimrc` setting (default `~/.u3kvimrc`) runs at startup,
  one Ex command per line (`"` starts a comment). Lines it cannot run, such as `syntax on`,
  go to **Plugins: Show Log**. **Vim: Reload vimrc** runs it again.
- **Splits** (`Ctrl-W`): a Vim window is a tab group here.
  - `Ctrl-W s` / `v` (`:sp` / `:vs`) move the tab into a new group below / on the right. The
    editor shows a file once, so the tab moves instead of opening a second view.
  - `Ctrl-W o` (`:only`) merges the groups. `Ctrl-W n` (`:new`, `:vnew`) opens a new file in
    a new group, and `Ctrl-W c` / `q` (`:close`) closes the tab. `:wincmd x` works too.
  - Moving: `Ctrl-W h j k l` (and the arrows) go to the group on that side, by where the
    groups are on screen (in a column split into rows, the one at the caret's height).
    `Ctrl-W w` / `W` go to the next / previous group in order, wrapping around, `Ctrl-W p`
    to the group active before, `Ctrl-W t` / `b` to the first / last group. With no group
    there, nothing happens.

  ![Two tab groups after :vs, the caret moved to the left one with Ctrl-W h](docs/images/tab-groups.png)
- **Remembered between sessions** (like `viminfo` / `shada`): the registers, the `:` and
  search histories, the last search (`n` after a restart) and substitute (`:&`), and the
  file marks `A`–`Z`.
  - Not kept: `"+` / `"*`, registers over 10,000 characters (Vim's `s10`), marks of
    untitled tabs. The histories keep 100 entries.
  - It lives in the plugin's storage in the editor's data folder, not in a project. The
    setting `vim.remember: false` forgets it.
- One insert session, one normal command, one `:` command, one `@` macro, the answers to a
  `:s///c` and a filter are each one undo step.

**Not yet**:
- A count before `Ctrl-W w` (go to window N): use `Ctrl-W t` and `w`.
- Insert-mode and command-line mappings (`:imap`, `:cmap`): typing in insert mode goes to the
  editor, so the plugin never sees it. `<expr>` mappings. `Ctrl-N` / `Ctrl-P` (use the
  editor's completion).
- `'errorformat'` (a fixed set of formats is read), `:vimgrep`, the location list (`:lmake`),
  `yS` / `ySS`.
- Vim script beyond Ex commands: variables other than `mapleader`, `if`, functions,
  autocommands. A vimrc's `|` does not separate commands.
- `:s///c` inside `:g`.
- Window sizes (`Ctrl-W + - < > =`) and two views of one file.

Marks do not follow edits made outside Vim commands, such as a formatter or the editor's own
commands.

**Status bar on narrow windows.** The editor puts plugin fields after its built-in fields,
which take about 1000 px. Up to editor 0.2.3 the bar does not fit its fields to the window,
so in a window about 1280 px wide (mostly on Windows, where the gaps between fields are
wider) the plugin's mode field can be cut off. The next editor release shrinks the fixed fields
to fit.

## Commands

| Command | What it does |
|---|---|
| **Vim: Toggle Emulation** (`vim.toggle`) | Switch the emulation off / on until restart |
| **Vim: Show Key Log** (`vim.show_key_log`) | The last keys: editor key → Vim key → mode |
| **Vim: Diagnose** (`vim.diagnose`) | A report for bug reports: the plugin's state, modes, undo groups, status fields, Ctrl keys, key log |
| **Vim: Reload vimrc** (`vim.reload_vimrc`) | Run the vimrc again, replacing the mappings it made |

## Settings

In the editor's settings, under `"vim": { … }`:

| Setting | Default | What it does |
|---|---|---|
| `vim.enabled` | `true` | The emulation is on (false: loaded, but keys behave as without it) |
| `vim.handle_keys` | `{}` | Which Ctrl keys Vim takes, e.g. `{"ctrl+v": true, "ctrl+r": false}`. See below |
| `vim.ignorecase` | `true` | Searches ignore case |
| `vim.smartcase` | `true` | With `ignorecase`: a pattern with an uppercase letter matches case |
| `vim.wrapscan` | `true` | Searches wrap around the end of the file |
| `vim.hlsearch` | `true` | Highlight every match of the last search until `:noh` |
| `vim.incsearch` | `true` | Highlight the match while typing a pattern |
| `vim.vimrc` | `"~/.u3kvimrc"` | A vimrc run at startup. Nothing happens if the file is missing. Point it to `~/.vimrc` to share yours. User settings only: a project's value is ignored |
| `vim.clipboard` | `""` | `"unnamedplus"` / `"unnamed"`: yanks, deletes and puts without a register use the system clipboard too. Empty: only `"+` / `"*` do (or the vimrc's `set clipboard=…`; changed back to `""` at runtime: only `"+` / `"*` again) |
| `vim.commentstring` | `{}` | `gc`'s comment per syntax id in Vim's form, e.g. `{"lua": "-- %s", "c": "/* %s */"}`; without one the editor's token for the syntax |
| `vim.makeprg` | `""` | What `:make` runs (`$*`: the arguments). Empty: `make` by its absolute path (or the vimrc's `set makeprg=…`); `:make` says `no make program found` without one. Back to `""`: the default again. User settings only: a project's value is ignored |
| `vim.grepprg` | `""` | What `:grep` runs. Empty: `rg --vimgrep $*` with ripgrep, else `grep -rn $* .`, the program by its absolute path (or the vimrc's `set grepprg=…`); `:grep` says `no grep program found` without either. Back to `""`: the default again. User settings only: a project's value is ignored |
| `vim.remember` | `true` | Remember registers, histories, the last search and file marks between sessions (false forgets them) |

**Ctrl keys.** On Windows and Linux, Vim takes every Ctrl key except Ctrl+C V X S Z A F P N W
Q K by default. Those keep the editor's shortcuts (copy, paste, save, …). Turn one over to
Vim with `handle_keys`, e.g. `{"ctrl+v": true}` for visual block or `{"ctrl+w": true}` for
the split commands. This holds in insert mode too: there `Ctrl-W`, `Ctrl-A` and `Ctrl-V` keep
the editor's shortcuts until you hand them over. In insert mode `Ctrl-O`, `D`, `H`, `R`, `U`
and `Y` also stay the editor's by default (Ctrl+D adds the next occurrence while you type);
`{"ctrl+d": true}` hands one over in every mode, `false` keeps it the editor's in every
mode. On macOS, Vim's Ctrl is the physical Control key and Command keeps the editor's shortcuts, so Vim takes them all.

## Install

Copy (or symlink) the `vim/` folder into the editor's user plugins folder (**Plugins: Open
Plugins Folder**). Register it in `plugins.json` one level above:
`{ "vim": { "enabled": true } }`. Then restart the editor. After code changes, **Plugins:
Reload Plugin…** is enough. A changed key map needs a restart. The repository README
describes the subfolder install of the next editor version.

## How it works

The plugin API has no raw key hook, so the plugin uses the editor's own key map:
- Every key Vim uses outside insert mode is bound to `vim.feed` with a `when` clause on
  the context key `vim.mode`.
- The key map in `plugin.json` is generated by `tools/vim_keymap.py`, and a test keeps it up
  to date.
- In insert mode, nothing is bound except `Esc` and a few Ctrl keys. Typing is the
  editor's. While `Ctrl-R` / `Ctrl-V` wait for their key, `vim.mode` is `insert_key`, so the
  next key comes to the plugin.
- What an insert typed (for `.`, macros and visual block `I` / `A`) is read back from the
  buffer: the text between the insert's start and the caret.

The engine (`engine/`) is pure Python on a small buffer protocol and returns effects: run
a command, scroll, open a file, jump to a mark in another tab. `main.py` glues it to the
API.

**Plugin API.** The plugin needs nothing but `untitled3000.api`:
- `ctx.set_context` for `vim.on`, `vim.mac`, `vim.ctrl.<letter>` (`vim.ictrl.<letter>` in
  insert mode) and `vim.mode` (per tab),
- `ctx.status_field` for the mode field and the command line field,
- `view.set_caret` for the block caret and overtype (`R`),
- `view.begin_undo_group` for an insert session (and the answers to `:s///c`) as one undo
  step,
- `ctx.on_text_input` for Option / AltGr letters and dead keys: swallowed in normal mode,
  used by the command line, a search and `f` / `t` / `r`,
- `view.scroll_to_line`, `scroll_lines`, `page_lines`, `shift_line` and `visible_lines` for
  `zt` / `zz` / `zb` and `Ctrl-E` / `Y` / `D` / `U` / `F` / `B`,
- `ctx.run_async` for shell commands and reading the vimrc,
- `window.groups`, `active_group` and `focus_group` (API 1.2) for `Ctrl-W h j k l w W p t b`,
- `ctx.clipboard` (API 1.3) for `"+` / `"*`, `ctx.storage` (API 1.3) for what is
  remembered between sessions, `ctx.diagnostics` (API 1.3) for the quickfix list, and
  `ctx.settings.inspect` (API 1.3) to read `makeprg`, `grepprg` and `vimrc` from the user
  settings without the project's layer.

`engine/comments.py` (the comment token of each syntax) is generated from the editor's
syntax table by `tools/vim_comments.py`; a test keeps it up to date.

The editor restores the caret, context keys, status fields and text handler when the plugin
is disabled or removed.

## Tests

- `tests/vim/`: the engine, on a fake buffer, plus the key map and the editor's install
  checks for this folder. They run with `uv run pytest`.
- `editor_tests/`: the plugin inside the real editor (wxPython). Keys are sent through the
  editor's key handler, as on a keyboard, and the tests use the editor's own GUI test
  fixtures. They run from an editor checkout that has the editor's dev environment
  (`uv sync`):

  ```
  cd <editor checkout>
  uv run python -m pytest -c <this repo>/editor_tests/pytest.ini <this repo>/editor_tests
  ```

  CI runs them in the **Plugins in the editor** job (Windows) against a pinned editor tag.
