# Changelog — Vim (`vim`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `vim/vX.Y.Z`.

## [Unreleased]

## [0.6.0] - 2026-12-30

### Changed
- Needs editor **0.11.0** (was 0.5.0): the plugin declares `"api": 2` and moves to the new
  Plugin API spellings, so it no longer loads on older editors; use the previous release there.
  Nothing else changes for users.

## [0.5.1] - 2026-12-02

### Security
- The default `'makeprg'` names `make` by its absolute, quoted path too, so `cmd.exe` cannot
  run a `make.bat` / `make.exe` planted in the project folder (`:make` runs there). Without
  `make` on `PATH`, `:make` reports "no make program found"; without `rg` and `grep`,
  `:grep` reports "no grep program found" instead of running a bare `grep`.
- The programs are looked up in `PATH`'s absolute folders only, not in the current folder
  (`shutil.which` on Windows looks there first) nor in a relative `PATH` entry.
- `vim.makeprg`, `vim.grepprg` and `vim.vimrc` are marked `"scope": "machine"` in
  `plugin.json`: editor 0.6.0 holds them back from an untrusted folder's settings (older
  editors ignore the field; the plugin keeps reading them from the user settings only).

### Fixed
- Changing `vim.makeprg` / `vim.grepprg` back to `""` at runtime restores the default
  (`make`, `rg` / `grep`) instead of keeping the old command; `vim.clipboard` back to `""`
  turns the clipboard option off again. A change to another `vim.` setting no longer
  replaces a value chosen with `:set` or in the vimrc.

## [0.5.0] - 2026-12-02

### Added
- **Surround** (surround.vim): `ys{motion}{target}`, `yss`, visual `S`, `cs{old}{new}`,
  `ds{target}`, with brackets (a blank inside for `( [ {`), quotes, any character and tags
  (`ysiw<em>`, `cst<div>`, `dst`); `.` repeats them.
- **Commentary** (commentary.vim): `gc{motion}`, `gcc`, visual `gc`: comment lines out at
  their common indentation, or in again. The token comes from the editor's syntax table
  (generated into `engine/comments.py`) or the new setting `vim.commentstring`.
- Text objects `it` / `at` (tag blocks).
- **Quickfix**: `:make` and `:grep` run `'makeprg'` / `'grepprg'` in the background and read
  the output into the quickfix list, shown as diagnostics (F8, the Problems pane);
  `:cnext :cNext :cprevious :cfirst :crewind :clast :cc :clist :copen :cwindow`. Options
  `makeprg` / `grepprg` (`:set`, settings `vim.makeprg` / `vim.grepprg`); `rg --vimgrep`
  when ripgrep is installed.
- **Insert-mode Ctrl keys**: `Ctrl-R {reg}`, `Ctrl-V {key}`, `Ctrl-O {command}`, `Ctrl-W`,
  `Ctrl-U`, `Ctrl-H`, `Ctrl-T`, `Ctrl-D`, `Ctrl-E`, `Ctrl-Y`, `Ctrl-A` (they were bound but
  did nothing).

### Changed
- **Insert-mode Ctrl keys are opt-in on Windows / Linux for `Ctrl-O D H R U Y`**: in insert
  mode they keep the editor's shortcuts (e.g. Ctrl+D adds the next occurrence) unless
  `vim.handle_keys` hands them over (`{"ctrl+d": true}`, which then applies in every mode).
  Normal mode is unchanged. The insert-mode bindings use the context key
  `vim.ictrl.<letter>`.
- The default `'grepprg'` names `rg` (or `grep`) by its absolute, quoted path, so `cmd.exe`
  cannot pick up an `rg.exe` / `rg.bat` planted in the project folder.
- `:make` / `:grep` jump to the first entry only when you are still in the tab you started
  them from; otherwise the status bar reports the number of entries (`:cc` goes).
- `:make` / `:grep` read at most 8 MB of output, and the status bar says when the output or
  the 10,000-entry limit cut the quickfix list. `:grep` columns (byte offsets in
  `rg --vimgrep`) are converted to character columns in non-ASCII lines.

### Security
- `vim.makeprg`, `vim.grepprg` and `vim.vimrc` are read from the user settings only: a
  project's `.untitled/project.json` (e.g. in a cloned repository) can no longer choose what
  `:make` / `:grep` run or which vimrc runs. A project value is ignored, with a one-time
  status message. `:set makeprg=` / `grepprg=` and the user's vimrc still work.


Needs Untitled 3000 0.5.0 (plugin API 1.3); on 0.3.0 / 0.4.0 stay on 0.3.0.

### Added
- **System clipboard registers** `"+` and `"*`: yank, delete and put through the system
  clipboard (`ctx.clipboard`), also `@+` and `:pu +`. Text another program copied is
  linewise when it ends with a line break; what Vim put there comes back linewise or
  blockwise as it was. `:reg` lists `"+`.
- **`'clipboard'`**: `:set clipboard=unnamedplus` / `unnamed` (also `+=`, `-=`, `&`, `?`, in
  the vimrc) and the setting `vim.clipboard`: yanks, deletes and changes without a register
  go to the clipboard too, and `p` / `P` without a register put its text.
- **Moving between tab groups**: `Ctrl-W h j k l` (and arrows) by the groups' positions on
  screen, `w` / `W` next / previous in order, `p` the group active before, `t` / `b` the
  first / last group (`Window.focus_group`, API 1.2).
- **Remembered between sessions** (viminfo / shada): registers (not `"+`, none over 10,000
  characters), the `:` and search histories (100 entries), the last search and substitute,
  and the file marks `A`–`Z`, in the plugin's storage (`ctx.storage`). Setting
  `vim.remember` (default `true`; `false` forgets them).

### Changed
- Needs Untitled 3000 0.5.0 (was 0.3.0).

## [0.3.0] - 2026-11-30

### Added

- **Key mappings**: `:map :noremap :unmap :mapclear` with their `n`, `v` / `x` and `o`
  forms, `<Leader>` and `:let mapleader`, `<silent> <nowait> <unique> <Nop>`, listings.
  `.` repeats a mapped change and macros record the typed keys.
- **vimrc**: the `vim.vimrc` setting (default `~/.u3kvimrc`) runs at startup, and
  **Vim: Reload vimrc** and `:source` run a file of Ex commands. Unsupported lines go to the
  Plugins log.
- **`:s///c`**: each match is shown and waits for `y n a q l` (`Ctrl-E` / `Ctrl-Y` scroll).
  The answers are one undo step.
- **Shell**: `:!cmd`, filters (`:{range}!cmd`, `!{motion}`, `!!`, `!` in visual mode),
  `:r !cmd` and `:r file`. Commands run in the background, with `%` (the file) and `!`
  (the previous command).
- **Splits**: `Ctrl-W s v o n c q`, `:split :vsplit :only :close :new :vnew :wincmd` on the
  editor's tab groups. Moving between groups (`Ctrl-W w h j k l p …`) waits for an editor
  API and says so.
- **`p` / `P` over a visual block**: a one-line text goes on every line, a block at the
  corner, lines below.
- `:normal!` runs keys without mappings.

### Changed

- `P` in visual mode keeps the register (as in Vim), and after putting over a characterwise
  selection the cursor ends on the last character put.

## [0.2.0] - 2026-11-30

### Changed

- The plugin uses the editor's **plugin API 1.1** instead of `host/shim.py` (removed): context keys,
  status fields, caret styles, undo groups, scrolling and typed text. It needs Untitled 3000
  **0.3.0** or later.
- Disabling or removing the plugin now restores the editor: block caret, status fields and the
  swallowed typing.
- `zb` puts the *last* display row of a wrapped line on the last row of the view. `Ctrl-D`,
  `Ctrl-U`, `Ctrl-F` and `Ctrl-B` count display rows, so they work across wrapped lines and folds.

### Removed

- The setting `vim.debug_keys` (raw key events of the editor widgets). **Vim: Show Key Log**
  and **Vim: Diagnose** remain.
- The macOS Control key guard: since editor 0.2.3 the physical Control key is `super`.

## [0.1.0] - 2026-11-30

### Added

- **Modes**: normal, insert, replace (`R`, the editor's overtype), visual, visual line and
  visual block (`Ctrl-V` / `Ctrl-Q`). A block caret outside insert mode, and the mode,
  pending keys and macro recording in a status bar field of the plugin's own.
- **Motions, operators, text objects** with counts, following Vim's rules. This covers `cw`
  as `ce`, exclusive to linewise, and `gq` / `gw` reflow to `textwidth` keeping the
  comment leader.
- **Registers** `" 0 1-9 - a-z A-Z _` (blockwise from visual block), and `.` repeat. The
  repeat includes the text an insert typed.
- **Visual block**: `d x y c s r ~ u U > < J I A $A D C`, `o` / `O`. `I`, `A` and `c` type
  on every line of the block.
- **Search** `/ ? n N * # g* g#`:
  - It works as a motion for operators.
  - It accepts Vim patterns (translated to Python `re`) and follows smartcase and
    wrapscan.
  - Matches are highlighted, the current one also while typing, and patterns have a
    history.
- **Command line** `:` with editing, history, Tab completion and ranges with marks and
  patterns. The Ex commands for files, tabs, editing (`:s :g :v :norm :sort` …), registers,
  marks, jumps, changes and options work, and any editor command runs by id.
- **Marks** `a-z`, `A-Z` (across files) and the special marks. They move with edits.
- The **jumplist** (`Ctrl-O` / `Ctrl-I`) works across tabs and files, and the **changelist**
  (`g;` / `g,`).
- **Macros** `q` / `@` / `@@` / `@:` record the text typed in insert mode and stop at a
  failing motion.
- **Ctrl keys**: on Windows and Linux, the editor keeps its common Ctrl shortcuts by default
  (`handle_keys`). On macOS, Vim's Ctrl is the physical Control key.
- Commands **Vim: Toggle Emulation**, **Vim: Show Key Log**, **Vim: Diagnose**.

[0.6.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/vim/v0.6.0
[0.5.1]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/vim/v0.5.1
[0.5.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/vim/v0.5.0
[0.3.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/vim/v0.3.0
