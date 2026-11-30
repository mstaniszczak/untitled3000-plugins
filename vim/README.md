# Vim (`vim`)

Vim emulation for Untitled 3000: modes, motions, operators, text objects, registers, visual
modes (characterwise, linewise, block), search, the `:` command line with Ex commands,
marks, jumps, macros, key mappings and a vimrc, shell filters and window commands. Typing in
insert mode stays the editor's own, so completion, auto-indent, brackets and multi-caret keep
working.

Needs Untitled 3000 **0.2.0** or later (tested on 0.2.0 and 0.2.3).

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
- **Text objects**: `iw aw iW aW i( a( ib i{ a{ iB i[ a[ i< a< i" a" i' a' i` a` ip ap is as`.
- **Actions**: `x X D C s S Y p P gp gP J gJ r R ~ i a I A gi gI o O u Ctrl-R Ctrl-A
  Ctrl-X ZZ ZQ gv`, and `.` (with a new count; it also repeats the text an insert typed).
- **Registers**: `"`, `0`, `1`–`9`, `-`, `a`–`z` (`A`–`Z` append), `_`; blockwise registers
  from visual block.
- **Visual**:
  - In visual and visual line mode: motions, `o`, and `iw` / `a(` … to extend. Commands on
    the selection: `d x y c s > < ~ u U J r p I A gq`.
  - In visual block mode: `d x y c s r ~ u U > < J I A $A D C p P`, with `o` / `O` for the
    corners.
  - `p` over a visual block puts a one-line text on every line of it, a block at its corner,
    lines below it. `P` in visual mode keeps the register; `p` puts the replaced text in it.
  - `I`, `A` and `c` type on the first line and repeat the text on the other lines at
    `<Esc>`. `A` pads short lines with spaces, `I` skips lines that do not reach the block.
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
  `!`), `textwidth` (`:set tw=72`, used by `gq`; the default is 79).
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
- **Windows** (`Ctrl-W`): a Vim window is a tab group here.
  - `Ctrl-W s` / `v` (`:sp` / `:vs`) move the tab into a new group below / on the right. The
    editor shows a file once, so the tab moves instead of opening a second view.
  - `Ctrl-W w W p t b h j k l` (and the arrows) go to another group. `Ctrl-W o` (`:only`)
    merges the groups. `Ctrl-W n` (`:new`, `:vnew`) opens a new file in a new group, and
    `Ctrl-W c` / `q` (`:close`) closes the tab. `:wincmd x` works too.
- One insert session, one normal command, one `:` command, one `@` macro, the answers to a
  `:s///c` and a filter are each one undo step.

**Not yet**:
- Insert-mode and command-line mappings (`:imap`, `:cmap`): typing in insert mode goes to the
  editor, so the plugin never sees it. `<expr>` mappings.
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
| **Vim: Diagnose** (`vim.diagnose`) | A report for bug reports: editor version, focus, context keys, raw key log |
| **Vim: Reload vimrc** (`vim.reload_vimrc`) | Run the vimrc again, replacing the mappings it made |

## Settings

In the editor's settings, under `"vim": { … }`:

| Setting | Default | What it does |
|---|---|---|
| `vim.enabled` | `true` | The emulation is on (false: loaded, but keys behave as without it) |
| `vim.handle_keys` | `{}` | Which Ctrl keys Vim takes, e.g. `{"ctrl+v": true, "ctrl+r": false}`. See below |
| `vim.debug_keys` | `false` | Log every raw key event to **Plugins: Show Log** (for key map problems) |
| `vim.ignorecase` | `true` | Searches ignore case |
| `vim.smartcase` | `true` | With `ignorecase`: a pattern with an uppercase letter matches case |
| `vim.wrapscan` | `true` | Searches wrap around the end of the file |
| `vim.hlsearch` | `true` | Highlight every match of the last search until `:noh` |
| `vim.incsearch` | `true` | Highlight the match while typing a pattern |
| `vim.vimrc` | `"~/.u3kvimrc"` | A vimrc run at startup. Nothing happens if the file is missing. Point it to `~/.vimrc` to share yours |

**Ctrl keys.** On Windows and Linux, Vim takes every Ctrl key except Ctrl+C V X S Z A F P N W
Q K by default. Those keep the editor's shortcuts (copy, paste, save, …). Turn one over to
Vim with `handle_keys`, e.g. `{"ctrl+v": true}` for visual block or `{"ctrl+w": true}` for
the window commands. On macOS, Vim's Ctrl is the
physical Control key and Command keeps the editor's shortcuts, so Vim takes them all.

## Install

Copy (or symlink) the `vim/` folder into the editor's user plugins folder (**Plugins: Open
Plugins Folder**). Register it in `plugins.json` one level above:
`{ "vim": { "enabled": true } }`. Then restart the editor. After code changes, **Plugins:
Reload Plugin…** is enough. A changed key map needs a restart. The repository README
describes the subfolder install of the next editor version.

## How it works

The editor's plugin API 1.0 has no key hook, so the plugin uses the editor's own key map:
- Every key Vim uses outside insert mode is bound to `vim.feed` with a `when` clause on
  the context key `vim.mode`.
- The key map in `plugin.json` is generated by `tools/vim_keymap.py`, and a test keeps it up
  to date.
- In insert mode, nothing is bound except `Esc` and a few Ctrl keys. Typing is the
  editor's.
- What an insert typed (for `.`, macros and visual block `I` / `A`) is read back from the
  buffer: the text between the insert's start and the caret.

The engine (`engine/`) is pure Python on a small buffer protocol and returns effects: run
a command, scroll, open a file, jump to a mark in another tab. `main.py` glues it to the
API.

**Beyond API 1.0.** `host/shim.py` is the only module that reaches editor internals. It uses
the public attributes of the API objects (`WxWindow.frame`, `WxView.editor`), never by
importing `wx` or `untitled3000.ui`, so the import lint passes. It provides:
- the context keys,
- the plugin's status bar fields,
- the block caret and overtype for `R`,
- undo groups spanning an insert session (and the answers to `:s///c`),
- switching tab groups for `Ctrl-W h j k l w p …`,
- a key guard for macOS: the physical Control key on editor versions before 0.2.3, and
  Option / AltGr letters in normal mode.

Every function degrades to plain API behaviour when an attribute is missing.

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

  CI runs them in the **Vim in the editor** job (Windows) against a pinned editor tag.
