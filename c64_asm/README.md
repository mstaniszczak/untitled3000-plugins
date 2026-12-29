# C64 Studio (`c64_asm`)

![C64 Studio: 6502 source with colours and the cycles of each instruction in the gutter, the selected raster loop's cycle sum in the status bar, the build message on the left](docs/images/overview.png)

6502 assembly and **C** for the **Commodore 64** in Untitled 3000: colours, cycle counts,
hovers that know the C64's memory map, completion, build-and-run with **ACME**, **64tass**,
**KickAssembler**, **ca65** or the **cc65** C compiler, **debugging in the VICE emulator**
(breakpoints, stepping by instructions or by C lines, registers, memory, disassembly, C
variables), **the 6502 code of your C next to it with the cycles of every C line**, a
**sprite editor**, a **charset editor**, a **PETSCII screen editor** and **.d64 disk
images**.

Needs Untitled 3000 **0.11.0** or later (the plugin declares `"api": 2`). On editors 0.5.0 to
0.10.x use `c64_asm/v0.4.0`.

## Getting set up

Install an assembler and VICE:

- [ACME](https://sourceforge.net/projects/acme-crossass/) (`acme`), or
  [64tass](https://sourceforge.net/projects/tass64/) (`64tass`), or
  [KickAssembler](http://theweb.dk/KickAssembler/) (a jar; set `c64_asm.kickass_jar`, needs
  Java);
- [VICE](https://vice-emu.sourceforge.io/) (`x64sc`);
- for C and for ca65 assembly: [cc65](https://cc65.github.io/) (`cl65`, `cc65`, `ca65`,
  `ld65` and its library folder with `include/`, `asminc/`, `lib/`, `cfg/`).

- macOS (Homebrew): `brew install acme tass64 vice cc65`; Linux: the distribution's `acme`,
  `64tass`, `vice` and `cc65` packages; Windows: the projects' downloads (VICE's GTK3 build,
  the cc65 Windows snapshot zip), then add their folders to PATH or name the programs in
  the settings.

Put them on PATH or name them in the settings below. A bare name is looked up only in the
absolute folders of PATH (never the current or the source's folder); a name with a folder
must be a full path. On Windows only `.exe` / `.com` programs run (not `.bat` / `.cmd`, which
go through `cmd.exe`). `c64_asm.kickass_jar` must be a full path too. Files ending in `.asm`, `.a`, `.a65`,
`.s65`, `.tas`, `.inc`, `.6502` or `.65s` get the features, and `.s` files that are 6502
code (see [Using it with ca65](#using-it-with-ca65); the GNU assembler's `.s` files of other
CPUs stay plain). Debugging needs ACME, 64tass, ca65 or cc65 (KickAssembler programs build
and run, but do not debug). C files (`.c`, `.h`) are covered in
[Using it with C](#using-it-with-c).

| Assembler | Picked when (`c64_asm.assembler` = `auto`) | Build | Debug |
|---|---|---|---|
| ACME | `!to`, `!byte`, `!source` … | `acme` | yes (its report) |
| ca65 | `.segment "CODE"`, `.proc` … `.endproc`, `.import` / `.export`, `.res`, `@local:` / `:` labels; any `.s` file in a folder with `.c` files | `ca65` + `ld65` (cc65 suite) | yes (ld65's debug file) |
| KickAssembler | `BasicUpstart2(…)`, `.pc =`, `//` comments | `java -jar KickAss.jar` | no |
| 64tass | `.cpu`, `.enc`, `.proc` … `.pend`, `.logical` | `64tass` | yes (its listing) |

**First steps**: open a folder with a `.asm` file (the example below), press **Ctrl+F5** to
build it and run it in VICE, then **F9** on a line and **F5** to stop there in the debugger.

| Key (in an assembly or C64 C file / while debugging) | Command |
|---|---|
| Ctrl+Shift+B | C64: Build PRG |
| Ctrl+F5 | C64: Build and Run in VICE |
| F5 | C64: Debug in VICE (Continue when stopped) |
| F9 | C64: Toggle Breakpoint |
| F6 / F10 / F11 / Shift+F11 | Pause / Step Over / Step Into / Step Out |
| Ctrl+F11 | C64: Step Instruction |
| Shift+F5 | C64: Stop Debugging |
| Ctrl+K, 6 (in a C64 `.c` file) | C64: Show 6502 Code |

## Using it

A typical session, with the small program of the screenshots (`main.asm`, ACME syntax: a
greeting printed with the KERNAL and raster bars in the border).

1. **Open or create a source file.** Open the folder with your program and its `.asm`
   file, or create a new file and save it as `main.asm` (any of the endings above works).
   The code gets colours, and the gutter shows the cycles of each instruction next to the
   line numbers (`4+`: one more when a page is crossed, `2+`: a branch). Select a few lines
   (the raster loop in the first screenshot) and the status bar sums them up:
   `Σ 24-29 cycles · 19 bytes`. Hover an instruction for its addressing modes and opcodes,
   or a number such as `$d020` for what lives there; completion offers instructions,
   directives and the file's labels. **C64: Toggle Cycle Counts** hides the cycles.
2. **Build.** **Ctrl+Shift+B** (**C64: Build PRG**) saves the file if it changed and
   assembles it into `build/main.prg` (with the VICE labels `main.vs` and the listing
   `main.lst`; the folder is `c64_asm.output_dir`). The status bar says
   `C64: main.prg built (115 bytes, acme)`, bottom left in the first screenshot. Errors and
   warnings become squiggles: F8 goes to the next one, the Problems pane lists them.
3. **Run in VICE.** **Ctrl+F5** (**C64: Build and Run in VICE**) builds and starts `x64sc`
   with the program autostarted, at normal speed, its labels loaded into VICE's monitor
   (`ALT+H` in VICE opens it):

   ![The example program running in VICE: the text printed by the KERNAL and raster bars in the border](docs/images/vice.png)

   Change the code and press Ctrl+F5 again: the VICE started before is closed first
   (`c64_asm.restart_vice`).
4. **Set a breakpoint and debug.** Put the caret on a line with an instruction and press
   **F9** (**C64: Toggle Breakpoint**): a red dot appears next to the line number (a click on
   the dot removes the breakpoint). **F5** (**C64: Debug in
   VICE**) builds the file, starts VICE under the debugger, opens the **C64 Debug** pane at
   the bottom and autostarts the program. When it reaches the breakpoint, the line lights
   up in yellow and the pane shows the machine's state:

   ![A debug session stopped on a breakpoint at line 28: the C64 Debug pane with the registers, flags, the disassembly from PC with source lines and the screen memory](docs/images/debug.png)

   On the left: the registers, the NV-BDIZC flags (the ones that changed are highlighted)
   and the disassembly from PC with the source line of each instruction. On the right: a
   memory window; type an address (`$0400` or decimal) or pick zero page, stack, screen,
   VIC-II, SID, colour RAM or CIA from the list. Then **F10** steps over (a JSR runs to its
   return), **F11** steps into, **Shift+F11** steps out to the RTS, **F5** continues to the
   next breakpoint, **F6** pauses a running program and **Shift+F5** stops and closes VICE;
   the pane's buttons (Continue, Pause, Over, Into, Out, Stop) do the same. F9 works while
   the program runs too. **C64: Toggle Debug Pane** shows or hides the pane. Debugging needs
   ACME or 64tass: their listing maps lines to addresses.
5. **Watch memory, set conditions, edit bytes, look at the screen.** With the program
   stopped (or before you start it):

   ![The C64 Debug pane stopped by a watchpoint: the hit line names the write and its instruction, the Screen tab shows the C64's screen with the VIC-II's registers decoded, the watchpoint and breakpoint lists on the right](docs/images/debug-pro.png)

   1. **A watchpoint.** Put the caret on an address or label in the code (`$d020`, `BORDER`,
      a C global such as `counter`) or select a range, and run **C64: Add Watchpoint**:
      pick **Write**, **Read**, **Read or write** or **Execute**. Or type it into the
      *Watchpoints* field of the pane (`$D020`, `$0400-$07E7`, `$0400..$07E7`, `53280`,
      `label`, `label+2`, a C variable: its whole size), tick R / W / X and press **Add**.
      When the program touches it, it stops and the line under the buttons says what
      happened: `Watchpoint $D020 ($D020): write of $D020 by STX $d020 at $0810
      (main.asm:6)`, and the editor goes to that line. The list shows each watchpoint's
      range, access, hits; untick one to switch it off, ✕ removes it.
   2. **A conditional breakpoint.** Put the caret on a breakpoint's line and run **C64:
      Breakpoint Condition and Hit Count** (or click the condition field of the breakpoint
      in the pane's *Breakpoints* list). Type a condition and press Enter: `X == $20`,
      `A != 0 && Y > $10`, `@io:$d012 == $30` (a memory byte; `@cpu:`, `@ram:` …), `RL >
      $80` (the raster line), `CY > 10` (its cycle). VICE checks it at every hit, so a
      condition costs no speed. **Numbers are hexadecimal** unless they start with `%`
      (binary) — `$20` and `20` are the same. Next to it, *ignore* skips that many hits
      first (for a loop: stop at the 100th pass). The condition shows under the line; the
      list counts the hits.
   3. **Edit memory.** In the **Memory** tab, click a byte, type the new value in hex and
      press Enter (Escape cancels): it is written at once (`$D020` changes the border).
      Bytes that changed since the previous stop are lit. The go-to field takes an address
      or a label; the last column shows the bytes as PETSCII or as screen codes.
   4. **The screen.** The **Screen** tab (or **C64: Show Screen and VIC State**) draws the
      C64's screen from memory at every stop — text or bitmap mode, the border, the
      sprites (with outlines and numbers: *sprite boxes*) — and decodes the VIC-II: the
      mode, the bank (`$DD00`), where screen and character set are (`$D018`; the character
      ROM or RAM), `$D011` / `$D016` (scroll, 24 / 25 rows, 38 / 40 columns, display on),
      the interrupts (`$D01A` / `$D019`), the colours, the raster line and cycle, and a
      table of the 8 sprites.
   5. **Count cycles.** Turn on `c64_asm.cycle_counter` in your user settings first (off by
      default: it opens VICE's text monitor, which has no password, on a local port for
      the length of the debug session). At every stop the pane then shows `+N cycles`
      since the stop before (VICE's stopwatch: interrupts and the VIC's stolen cycles
      included). To time a piece
      of code, stop at its start, put the caret on the line after it and press
      **Ctrl+F10** (**C64: Run to Cursor (Count Cycles)**): the status bar says `213 cycles
      from $0810 to $0832`. F10 over a `JSR` gives the subroutine's cycles the same way.
6. **Draw a sprite.** Select the 21 `!byte` / `.byte` lines of a sprite (63 bytes) and run
   **C64: Sprite Editor** from the command palette (without a selection, draw a new one).
   The **C64 Sprite** pane opens on the right:

   ![The sprite editor with a ship: the 24 x 21 grid, the colours, the tools and the preview](docs/images/sprite.png)

   Click or drag on the grid to paint, right-click to erase. **Hires** or **Multicolor**
   (then pick the pen: the sprite colour or $D025 / $D026), the background and sprite
   colours from the C64 palette, **Clear**, **Invert**, flip and shift by a pixel; the
   preview below shows the sprite at twice its size. **From selection** reads the selected
   lines again; **Into code** writes the sprite back into the file, 21 lines of three bytes
   in binary, so the shape shows in the source: it replaces the selection, or goes above
   the caret's line when nothing is selected.
7. **Edit a character set.** Put the caret in the `!byte` / `.byte` lines of a character
   set (8 bytes a character, up to 256 characters; a C array such as
   `unsigned char charset[] = {...};` in a `.c` file) and run **C64: Edit Charset at
   Caret**. No set yet? **C64: Insert New Charset / Screen** writes one above the caret's
   line — blank, or a copy of the C64's upper or lower case set read from your VICE
   install — and opens it. The **C64 Charset** pane opens on the right:

   ![The charset editor with a chunky game font: the A enlarged on the 8 x 8 grid, the characters and game tiles below it, the font's !byte lines on the left](docs/images/charset.png)

   Click a character in the overview (16 x 16) to edit it on the grid: click or drag to
   paint, right-click to erase. **Hires** or **Multicolor** (pen 01 = $D022, 10 = $D023,
   11 = the character's colour), the background and character colours, **Clear**,
   **Invert**, flip, rotate (hires), roll by a pixel, **Copy** / **Paste** a character,
   **Undo** (Ctrl+Z). **Start from** replaces the whole set with the ROM's upper or lower
   case set (when VICE and its `C64/chargen` ROM are installed; otherwise only **Blank**)
   or a blank one. **Into code** writes the set back into the lines it came from as one
   undo step, as many characters as were there (a C array's declared size wins), and it
   looks like the original: the directive the block was read with (`!byte`, `!8`,
   `.byte`, `.byt` ...), the number format of its first value (`$3c`, `$3C`, `%00111100`,
   `60`, `0x3c`), the values on each line, each line's indent and trailing comment, and
   the comment-only and blank lines between the data lines stay where they were. A file
   whose assembler is not known (no setting, no marker such as `*=` or `.cpu`) keeps its
   directive too. A new set is written one line per character with its number (`!byte`
   for ACME, `.byte` for 64tass / KickAssembler / ca65, `0x..` in C). In a C array, a
   comment in front of a line's values or across lines is not kept (the number format and
   the values a line are). **From caret** reads the set at the caret again.
8. **Draw a screen.** Put the caret in a screen block (1000 screen codes, then 1000
   colours and the border and background colour; the insert command writes `screen` and
   `screen_colors` this way) and run **C64: Edit Screen at Caret**. The **C64 Screen**
   pane shows the 40 x 25 screen in its border:

   ![The PETSCII screen editor: a title screen with a box, text and a ground line drawn with the charset editor's font, the 256 characters to draw with, the screen's !byte lines on the left](docs/images/screen.png)

   Pick a character from the palette below the screen (all 256 screen codes of the chosen
   **Charset**: the ROM's upper or lower case set, or the **Charset editor**'s set as you
   edit it) and a **Colour**, then: **Draw** (drag; right-click picks the character and
   colour under the mouse), **Colour** (paint the colour only), **Text** (click a cell
   and type; Enter goes to the next line, **Reverse** types reversed characters), **Line**
   and **Rect** (drag), **Fill** (the area of the same character and colour), **Select**
   (drag), then **Copy** (Ctrl+C) and **Paste** (Ctrl+V, then click where the block
   goes). **Border** and **Background** set the frame's colours, **Undo** (Ctrl+Z) takes
   back a step, **Clear** fills the screen with spaces. **Into code** writes the screen
   back as one undo step, keeping the block's layout and comments like the charset editor:
   the screen codes, the colours and the border and background colour (a block of 2000
   bytes stays 2000). A block of only the 1000 screen codes grows: in assembly a
   `; colours` line, 25 lines of colours and a line with the border and background colour
   are added after it; a C array of exactly 1000 gets the screen codes only, and the
   status bar says so. Without a screen at the caret, **Into code** writes a new block
   above the caret's line.
9. **Make a disk image.** **C64: Build Disk Image (.d64)** (command palette) builds the
   program and writes `build/main.d64` with it on (VICE's `c1541`); the status bar gives
   the line to load it, `LOAD"main",8,1`. Attach the image in VICE (or start
   `x64sc build/main.d64`) to load it the way a real C64 would.

## Using it with ca65

ca65 is the cc65 suite's assembler: its `.s` files go with C in cc65 projects, or make a
program of their own. They get the same colours, cycles, Σ, hovers and completion as the
other assemblers, and F12 (*Go to Definition*) on a label goes to it — a cheap local label
`@loop` to the one of its scope, `:-` / `:+` to the unnamed label they mean.

1. **Write a `.s` file.** A file is ca65's when it uses ca65's own syntax: `.segment
   "CODE"`, `.proc main` … `.endproc`, `.import` / `.export` / `.importzp`, `.res`,
   `.setcpu`, `.macpack`, cheap local labels (`@loop:`) or unnamed labels (`:` with `bne
   :-`); a cheap local label alone picks ca65 only in a `.s` file (in an `.asm` file
   another assembler's syntax wins). A `.s` file next to `.c` files is always ca65's (cc65 assembles it with the C) once
   it has 6502 instructions; a `.s` file with GNU assembler directives (`.globl`,
   `.section`, `%eax` …) never is (a `.c` file created or deleted outside the editor is
   noticed within a few seconds). `c64_asm.assembler` = `ca65` forces it. Zero page
   symbols (`.importzp ptr1`, labels in `.zeropage`) and the `z:` / `a:` prefixes give the
   right cycles; `.lobyte()` / `.hibyte()`, `<` / `>` work in values.
2. **Build and run.** **Ctrl+Shift+B** / **Ctrl+F5** assemble every `.s` file of the folder
   with `ca65 -t c64 -g` and link them with `ld65 -C c64-asm.cfg -u __EXEHDR__ … c64.lib`
   (both from cc65's library folder, by their full paths; without that folder nothing is
   built, as for C):
   cc65's stock configuration for an assembly program, with its BASIC header (`10 SYS
   2061`), so the `.prg` autostarts and your `CODE` segment starts at `$080D`. The program
   is called after `main.s` when there is one, else after the file you are in, and that
   file is linked first: `SYS 2061` enters the start of its `CODE` (with `irq.s` and
   `main.s`, the program starts at the first instruction of `main.s`'s `CODE`); the outputs
   go to `build/` as for C (`.prg`, `.dbg`, `.lbl`, `.map`, `build/obj/`). Put files that
   others `.include` in `.inc` files (every `.s` file is assembled). With a `-C` of your own
   in `c64_asm.ld65_args` that configuration is used instead (and no BASIC header is asked
   for). In a folder with `.c` files the `.s` file builds the folder's C program. ca65
   assembles `.s` files only: building an `.asm` or `.inc` file with `c64_asm.assembler` =
   `ca65` stops with a message (rename it, or build the `.s` file that includes it).
3. **Debug.** **F9** on a line and **F5**: the breakpoints come from ld65's debug file, as
   for C, in pure ca65 programs and in the `.s` files of C programs. When the program
   stops in a `.s` file, F10 / F11 / Shift+F11 step by instructions (a JSR runs through,
   into, to the RTS); back on a C line they step by C lines again.

## Using it with C

C programs are compiled with **cc65** for the C64 and use the same keys as assembly. The
steps, with the program **C64: New C Program** writes:

1. **Create a program.** Open a folder (an empty one is fine) and run **C64: New C
   Program** from the command palette: it writes `main.c` (a border colour, `cputs` text,
   a loop that changes the border on a key press) and opens it. It never replaces an
   existing `main.c`: then the starter opens in a new tab instead. In a C64 C file, typing
   `c64main` offers the same as a snippet.
2. **Let clangd know cc65.** The editor runs clangd for C files; without help it uses the
   system's headers and flags cc65's (`__fastcall__`, `c64.h`). Run **C64: Set Up C
   Project**: it writes `compile_flags.txt` into the project folder with
   `-isystem<cc65>/include`, `-nostdinc`, cc65's predefined macros (`__CC65__`, `__C64__`,
   `__CBM__`, `__CC65_STD__`) and its keywords defined away (`-D__fastcall__=` …), and a
   `.clangd` that hides the one error clang gives on cc65's own `c64.h` (it declares its
   drivers as `extern void c64_..._drv[];`, an array of `void`). It writes only when you
   run it; when a file exists and differs it asks first (replace / keep), and it does not
   write through a symbolic link. Restart clangd (**LSP: Restart**) to use them. The files
   also mark the folder, and its subfolders, as C64 code (see `c64_asm.c_files` below).
3. **Write code with help.** Hover a cc65 function (`cputsxy`, `joy_read`, `memset`) for
   its prototype, the header's comment and the header's name; a constant (`COLOR_BLUE`)
   for its value and colour; `VIC.bordercolor`, `SID.amp` or `CIA1.pra` for the register's
   address and what it does (`$D020`, the border colour); a number (`0xD020`, `53280`) for
   the memory map. Completion offers the library's functions and constants, the register
   names after `VIC.` / `SID.` / `CIA1.` / `CIA2.`, and a few snippets (`c64main`,
   `waitraster`, `border`, `poke`, `joyread`). The headers are read from your cc65 install
   (nothing of cc65 is copied into the plugin). When you save, cc65 checks the file
   (`c64_asm.c_check_on_save`, from your user settings; only in a folder you trusted, which
   needs Untitled 3000 0.6.0) and its errors and warnings become squiggles.

   ![A C file with the hover on VIC.bordercolor: the register's address $D020 (53280), the comment from cc65's header and the C64 memory map's entry](docs/images/c.png)
4. **Build.** **Ctrl+Shift+B** compiles the folder's program into `build/main.prg` (see
   [What a C build compiles](#what-a-c-build-compiles)), with `main.dbg` (the debugger's
   map of lines to addresses), `main.lbl` (VICE labels), `main.map` and the object files in
   `build/obj/`. cc65's, ca65's and ld65's errors and warnings become squiggles and
   Problems entries; ld65's "unresolved external" points at the C line that uses the name.
5. **Run.** **Ctrl+F5** builds and starts it in VICE, as for assembly. **C64: Build Disk
   Image (.d64)** puts it on a disk image.
6. **Debug.** **F9** on a C line sets a breakpoint (on the line's first address), **F5**
   builds, starts VICE under the debugger and stops there: the C line lights up and the
   **C64 Debug** pane shows the registers, the disassembly, memory and the program's
   **global and static variables** (address, size, value; 1- and 2-byte ones as numbers,
   longer ones as bytes). Then **F10** runs the C line (calls run through), **F11** goes to
   the next C line, into a called C function, **Shift+F11** runs until the current
   function returns, **Ctrl+F11** (or the pane's **Instr**) runs one instruction, **F5**
   continues. Breakpoints in the folder's ca65 `.s` files work too.

   ![A C debug session stopped on a breakpoint at main.c line 12: the C line highlighted, the C64 Debug pane with the registers, the global variables score and frames with their addresses and values, the disassembly with C line numbers, and VICE showing the program's text](docs/images/c-debug.png)

Programs with a long loop on one line (waiting for a key) do not block the editor: after a
few thousand instructions the step lets the program run with temporary breakpoints on the
C lines and stops at the next one reached.

### 6502 code for your C

What does `VIC.bordercolor = i;` cost? **C64: Show 6502 Code** shows the assembly cc65
makes of the file you are editing, next to it, with the cycles and bytes of every
instruction, C line and function:

![The 6502 Code pane next to a C file: cc65's assembly grouped by C line, each line's C text with its cycles and bytes, the cycles of every instruction, the function's total, and the caret's line lit up in both](docs/images/c-asm.png)

1. **Open it.** In a C64 C file (`.c`), press **Ctrl+K, 6** or run **C64: Show 6502 Code**
   from the command palette (or *View: Toggle Side-by-Side Preview* and pick **6502**). The
   pane opens on the right; *View: Toggle Side-by-Side Preview* hides it again. The pane
   runs cc65 as you type, so with Untitled 3000 0.6.0 or later it compiles only in a
   folder you trusted: elsewhere it says so, and after *Project: Trust This Folder* it
   compiles. Older editors have no trusted folders, so there (as for the check on save)
   nothing runs by itself: the pane compiles when you run *C64: Show 6502 Code*, click its
   **Compile** button or pick another optimisation, and dims the code once you edit the
   file. A hidden pane compiles when it is shown again, not on every save.
2. **Read it.** For each C function: its name and total (`Σ 95-102 cycles · 62 bytes`);
   for each C line: its text and the sum of all its instructions (a line whose code comes
   in pieces, like a `for`, shows the same sum at each piece); for each instruction: its
   cycles as in the gutter (`5+`: one more when an index crosses a page, `2+`: a branch,
   3 taken, 4 taken to another page) and a tooltip with the range and the bytes. The sums
   count each instruction once: a loop's body is not multiplied by its turns.
3. **cc65's runtime.** cc65 keeps parameters and locals on its own stack and calls small
   routines of its library for that and for arithmetic (`jsr pushax`, `jsr tosmulax`, `jmp
   incsp2`). Such a call counts as the `JSR` / `JMP` only — the routine's own cycles are
   not added (the bar's **ⓘ** says so). The routine's name is dotted: hover the row for
   what it does (the common ones are described; `tosmulax` and `tosdivax` are loops of many
   cycles). Locals in zero page (`register` with `-Or`) or `static` variables avoid most of
   them; the pane shows the difference as you type.
4. **Follow the lines.** The caret's C line lights up its instructions (and the bar shows
   its sum); hovering a row marks its C line with a bar next to the line number, a click puts the caret
   there. Each C line has its own colour band.
5. **Pick the optimisation.** The pane's list chooses cc65's optimisation for the pane only
   (`none`, `-O`, `-Oi`, `-Or`, `-Os`; it starts at `c64_asm.cc65_optimize` and is kept per
   tab); builds keep `c64_asm.cc65_optimize`.

The pane compiles the text in the editor, saved or not, a moment after you stop typing
(cc65 runs in the background into a temporary folder; a newer compile stops an older one,
at most 30 s, the first 4 MB of assembly and 20 000 rows are shown). It uses the build's
settings: cc65 from the folder of `c64_asm.cl65` and `c64_asm.cc65_args` (both from your
user settings only), the file's folder and cc65's `include` folder for `#include`. cc65's
errors show at the top of the pane (the squiggles come from the check on save and the
build).

### What a C build compiles

The C file you are in — or, for a header, its folder — and **every other `.c` and ca65 `.s`
file of the same folder** (not subfolders), linked into one program named `main` when
there is a `main.c`, else after the file you are in. A single loose file builds alone.
An `X.s` next to an `X.c` is skipped (that is cc65's own output). Over 64 files, use a
makefile. The plugin runs `cc65`, `ca65` and `ld65` itself (from the folder of
`c64_asm.cl65`) rather than `cl65`, because `cl65` writes its temporary `X.s` next to the
sources and would overwrite a hand-written one; every output goes to the build folder
(`c64_asm.output_dir`, with the same rules as for assembly; `build/obj/` for the object
files), and none of them is written through a symbolic link.

Which C files count as C64 code (the keys, hover, completion, the check on save):
`c64_asm.c_files` = `auto` (the default) takes a file that includes a cc65-only header
(`c64.h`, `cbm.h`, `peekpoke.h`, `6502.h`, `joystick.h`, `tgi.h` …) or lies in a folder set
up by **C64: Set Up C Project** (or under one, inside the project); `always` takes every C
file, `never` none. The commands from the palette build any C file. In a C64 C file
**F5**, **F9**, **F10**, **F11**, **Shift+F11**, **Ctrl+F5** and **Ctrl+Shift+B** are the
C64 keys above, not the editor's own C debugging and build keys; with `never` (or in a C
file that is not C64 code) the editor's keys stay.

**cc65's library folder** (headers, `c64.lib`, `c64.cfg`) is found from the `cl65` program:
`CC65_HOME` when set, else the install's own layout (`share/cc65` next to `bin/` as in
Homebrew and Linux packages, or the folder above `bin\` as in the Windows snapshot, also
behind a symbolic link), else what `cl65 --print-target-path` says; never from the project.
Without it nothing of cc65 runs (no build, no check on save, no hover): the tools would look
for `c64.cfg`, `c64.lib` and headers in the project's folder instead. The message names the
fix: set `CC65_HOME` to the folder with `include/c64.h` (an absolute path), or point
`c64_asm.cl65` at the `cl65` of a complete install. A build passes the install's include
folders, `cfg/c64.cfg` (unless your `c64_asm.ld65_args` name a `-C` / `-t`) and
`lib/c64.lib` by their full paths, so a `c64.cfg` or `c64.lib` in the project's folder is
not picked up in their place.

## Using it with BASIC

Commodore **BASIC V2** (the C64's own BASIC) is written in `.bas` files in **petcat's text
form** — the form VICE's `petcat` tool reads and writes: lower case letters are the C64's
normal letters, capitals its shifted (graphics) characters, and inside strings `{clr}`,
`{red}`, `{down}`, `{2 down}`, `{rvon}`, `{CBM-A}`, `{$93}` or `{147}` stand for the control
characters. No tool is needed: tokenizing, listing and renumbering are the plugin's own.

1. **Open or write a program.** A `.bas` file is taken as C64 BASIC when its folder has
   other C64 files (`.prg`, `.d64`, `.t64`, assembly, `.sbas`) or the file has a petcat
   control code (`{clr}`, `{red}` …) in it; other `.bas` files (QBasic, FreeBASIC …) stay
   plain. `c64_asm.basic_files` = `always` / `never` overrides that. To start from a
   program you have as a `.prg`, run **C64: Open BASIC PRG as Listing**: it opens the
   listing in a new tab (save it as a `.bas`).

   ```basic
   10 print "{clr}{wht}hello"
   20 for i=0 to 15:poke 53280,i:next i
   30 if peek(197)=64 then 20
   40 sys 49152
   ```
2. **Write it with help.** Keywords, numbers (line numbers too), strings (and `DATA`
   text), control codes, variables and `REM` get colours — the assembly colours, since the
   editor has only 8 highlight slots for all plugins. Hover a keyword for what it does and
   its token (`POKE` · `$97`), a control code for its byte, a number after `POKE`, `PEEK`,
   `SYS` or `WAIT` for the C64 memory map (`53280` is the border colour), and an address
   after `SYS` for the **assembly label** there when the build folder has a VICE label
   file (`build/*.vs`, `.lbl`) — handy for BASIC that calls your machine code. A `GOTO`
   target shows its line; a line number how many jumps go to it. Completion offers the
   keywords, and the control code names after `{` inside a string.
3. **Check it.** Squiggles mark: a `GOTO` / `GOSUB` / `THEN` / `ON … GOTO` / `RUN` / `LIST`
   target that does not exist; a line without a number, a duplicate line number or one out
   of order; a line number over 63999; a line longer than the screen editor takes (80
   characters) or than a tokenized line may be (255 bytes); two variables that are the same
   for BASIC V2, which only looks at the first two letters (`score` and `scale` are both
   `SC`); a keyword hiding inside a name (`fort` is `FOR T`, `ifa` is `IF A`); an unknown
   control code; and capitals (shifted characters) outside strings.
4. **Find your way.** **F12** on a jump target goes to that line; **C64: Find BASIC
   References** (**Shift+F12**) lists the lines that jump to the caret's line. **C64: Go to
   BASIC Line** picks a line by its number, for the `?SYNTAX ERROR IN 120` the C64 printed.
   A file over 400 K characters (far more than a C64 holds) is not analysed: colours,
   squiggles, hovers, F12, references, Go to BASIC Line and renumbering are off in it.
5. **Renumber.** **C64: Renumber BASIC** asks for the first number and the step (10, 10)
   and renumbers the lines and every jump to them — `GOTO`, `GOSUB`, `THEN 100`, `ON X
   GOTO 10,20,30`, `RUN 50`, `LIST 10-50`, `GO TO` — in one edit (one undo). A jump to a
   line that does not exist is left as it is and reported. The renumbering runs in the
   background; if you type meanwhile, the file is left as you typed it.
6. **Build and run.** **Ctrl+Shift+B** tokenizes the file into `build/<name>.prg` (loading
   at `$0801`, `c64_asm.output_dir` as for assembly); **Ctrl+F5** builds and starts it in
   VICE (without monitor labels: a BASIC build writes none, and a `.vs` file found in the
   build folder is never handed to VICE). The plugin's tokenizer does what the C64's own input routine does; its bytes are
   the same as `petcat -w2`'s (the tests compare them when petcat is installed), except
   where petcat differs from the C64: the C64 reads `?` as `PRINT`, takes the first keyword
   for an abbreviation (`pO` is `POKE`, petcat makes it `POS`) and keeps `DATA` text as
   written, and the plugin also reads control codes in `REM` and `DATA` text. To use petcat
   itself, set `c64_asm.basic_tokenizer` to `petcat` (and `c64_asm.petcat` if it is not on
   PATH) in your user settings.
7. **Debug.** **F9** on a line sets a breakpoint on that BASIC line, **F5** builds and
   starts VICE under the debugger: it stops when the line is about to run (a checkpoint
   on the BASIC ROM's line loop, with the line number as a condition), the line lights up
   and the **C64 Debug** pane shows the **BASIC variables** — floats, integers (`B%`),
   strings (`C$`) and arrays (`D(3)`: the first elements) — read from the C64's memory,
   with the registers and memory as for assembly (the bytes changed since the stop before
   lit, `+N cycles` since then, watchpoints). The pane's breakpoint list shows each BASIC
   line's hits and takes hits to ignore (`2`: it stops on the third pass); a BASIC line
   takes no condition: a breakpoint with one is left out until you remove the condition
   (the pane says so). **F10** / **F11** run to the next BASIC
   line (Shift+F11 has no meaning in BASIC), **F5** continues. A BASIC error (`?DIVISION
   BY ZERO`) stops the program too: the pane shows the error and the line it happened in.

   ![A structured BASIC file next to the BASIC it compiles to: the caret's line lit up in both, the long names mapped to two-letter ones](docs/images/basic.png)

### Structured BASIC

`.sbas` files are BASIC V2 without line numbers. **Ctrl+Shift+B** compiles them into a
normal numbered listing and tokenizes that; **C64: Show Generated BASIC** (**Ctrl+K, B**)
shows the listing next to the source — the caret's line lights up its BASIC line, a click
on a BASIC line goes to its source line.

<table>
<tr><th><code>game.sbas</code></th><th>The BASIC it becomes</th></tr>
<tr><td>

```basic
const BORDER = $d020
score = 0
main:
  score = score + 1
  poke BORDER, score and 15
  if score < 10 then
    goto main
  else
    print "done"
  end if
do
  get key$
loop until key$ <> ""
```

</td><td>

```basic
10 sc=0
20 sc=sc+1:poke 53280,sc and 15:if(sc<10)=0 then 40
30 goto 20
40 print"done"
50 get ke$:if(ke$<>"")=0 then 50
```

</td></tr>
</table>

- **Labels** instead of numbers: `name:` at the start of a line; `GOTO name`, `GOSUB
  name`, `IF … THEN name`, `ON k GOTO a, b, c` and `RUN name` jump there. A number as a
  target is an error, and so is `RESTORE name` (BASIC V2's `RESTORE` takes no line).
- **Free layout**: indentation, blank lines, comments after `'` (left out of the
  listing), `REM` (kept, or left out with `c64_asm.basic_strip_rem`), and a `\` at the end
  of a line continues it on the next.
- **Long names**: `score`, `player_x$` become unique two-letter names (`sc`, `pl$`),
  never a keyword; names of one or two letters stay, `ti`, `ti$` and `st` are the C64's.
  Hover a name to see what it became; the debugger shows the variables by your names
  (`score (SC)`). No keyword-in-name or first-two-letters trouble.
- **`const NAME = value`** (a number, `$d020`, `%1010` or a string) is put in where the
  name is used.
- **Blocks**: `IF cond THEN` … `ELSEIF cond THEN` … `ELSE` … `END IF`; `DO` [`WHILE` /
  `UNTIL` cond] … `LOOP` [`WHILE` / `UNTIL` cond]; `WHILE cond` … `WEND`; `EXIT DO` /
  `EXIT WHILE`. They become `IF … THEN` and `GOTO`.
- **Packing**: the statements of several source lines share a numbered line (joined with
  `:`) up to 80 characters, except at a jump target, after an `IF` (the rest of the line
  would belong to it) and after `GOTO`, `RETURN`, `END`, `RUN`, `STOP` and `REM`.
  `c64_asm.basic_pack` = `false` gives one numbered line per source line (then stepping
  goes by source lines). `c64_asm.basic_start` / `c64_asm.basic_step` set the numbers.
- **Checks**: an unknown or duplicate label, a variable used before it gets a value (it
  would be 0), a block without its end, a generated line too long, and the problems of the
  generated listing — all shown on the source line they come from.
- **Debugging and errors** work on the source: breakpoints, stepping and the line that
  lights up map through the generated line numbers; **C64: Go to BASIC Line** lists the
  generated lines, so `?SYNTAX ERROR IN 120` leads to the source line.

## Versions and platforms

- **VICE 3.5 or newer** for debugging: the debugger talks to VICE's binary monitor
  (`-binarymonitor`), which VICE has since 3.5.
- Tested with **ACME 0.97**, **64tass 1.60.3243**, **VICE 3.10** (`x64sc`, `c1541`) and
  **cc65 2.19 from Homebrew** (its programs report `V2.18`; ca65 and ld65 from it too). Linux distributions package
  cc65 as `cc65` (library in `/usr/share/cc65`).
  KickAssembler's command line and messages are covered by unit tests only (no real
  KickAssembler run).
- Tested on **macOS** only so far. Windows and Linux are untested: the plugin uses nothing
  platform-specific, but reports are welcome.
- Windows: the official VICE zip (the GTK3 build, e.g. `GTKVICE-3.10-win64.zip`) has the
  programs in its `bin\` folder — `GTKVICE-3.10-win64\bin\x64sc.exe` and
  `GTKVICE-3.10-win64\bin\c1541.exe`. Add that folder to PATH, or set `c64_asm.vice` and
  `c64_asm.c1541` to the full paths.
- Windows, cc65: the snapshot zip (`cc65-snapshot-win64.zip`) has `bin\cl65.exe`,
  `bin\cc65.exe`, `bin\ca65.exe` and `bin\ld65.exe` with `include\`, `lib\` and `cfg\`
  next to `bin\`: add `bin` to PATH or set `c64_asm.cl65` to the full path of `cl65.exe`.

## Programs come from your user settings

The settings that name a program or its arguments — `c64_asm.acme`, `c64_asm.tass`,
`c64_asm.java`, `c64_asm.kickass_jar`, `c64_asm.vice`, `c64_asm.c1541`,
`c64_asm.extra_args`, `c64_asm.vice_args`, `c64_asm.cl65`, `c64_asm.cc65_args`,
`c64_asm.ld65_args`, `c64_asm.petcat` and `c64_asm.basic_tokenizer` — and `c64_asm.c_check_on_save`, which runs cc65 by itself on every
save, and `c64_asm.monitor_port` (the port the debugger connects to) — are read from your user settings (and the defaults) only. A project's `.untitled/project.json` comes with a cloned repository, so its
values for them are ignored (the status bar says so once). They are also marked
`"scope": "machine"`, so Untitled 3000 0.6.0 and later hold them back from an untrusted
folder's `project.json` as well. The other settings work per project as usual.

**Where builds write.** `c64_asm.output_dir` may differ per project, but a project's value
must be a folder inside the source's folder: an absolute path, a drive (`C:`), or `..` or a
symbolic link leading out of it is ignored (the status bar says so once) and the build goes
to your own value or `build`. Only your user settings may name a folder elsewhere
(`"c64_asm.output_dir": "/home/me/c64-builds"`). A `.prg`, `.vs`, `.lst` or `.d64` there
that is a symbolic link is not written through: the build stops and names it. ACME also
writes a symbol list, `<name>.sym` next to the `.prg`: the plugin always names that file
(`-l`, ACME's `--symbollist` / `--labeldump`), so a source's `!sl "../elsewhere"` / `!symbollist` writes nothing outside
the build folder (ACME warns that the file is already chosen; the plugin hides that
warning). 64tass has no directive that writes a file (its outputs come only from the command
line the plugin builds), and KickAssembler's `.file` / `.disk` / `.plugin` need a trusted
folder (below).

Building code you did not write is running code you did not write: **KickAssembler** can
load Java plugins named in the sources (`.plugin`), which run with your rights, and every
assembler reads whatever files the source includes. With Untitled 3000 0.6.0 or later,
KickAssembler builds only in a folder you trusted (*Project: Trust This Folder*); elsewhere
the build stops with a message saying so. ACME and 64tass have no plugins and build
anywhere. Older editors have no trusted folders, so there KickAssembler does not build at
all (nothing says the folder is safe); update the editor, or build with ACME or 64tass. cc65, ca65 and ld65
have no plugins either; a C build (and the check on save) reads the files the sources
include. The check on save runs without a command from you, so with Untitled 3000 0.6.0 or
later it runs only in a trusted folder (like KickAssembler); older editors have no trust,
so there it does not run (build with *C64: Build PRG* instead). The 6502 Code pane follows
the same rule: in a trusted folder it compiles as you type; on an editor before 0.6.0 it
compiles only when you ask (*C64: Show 6502 Code*, its **Compile** button, or another
optimisation).

The debugger asks the system for a free port and then starts VICE on it, so another local
process could take the port in between and receive the debugger's connection. This is a
local-only window of a moment on `127.0.0.1`; on a shared machine, do not debug while
untrusted users run programs on it.

## What it does

- **Colours** for instructions, labels, numbers, directives (`!byte`, `.text`, `*=`,
  `BasicUpstart2`, `.segment`), strings and comments (`;`, and `//` for KickAssembler). The editor has
  no 6502 syntax, so these are the plugin's highlights. They and the cycle counts follow
  typing a moment after the last change; files over 400 K characters (big generated data
  includes) get neither.
- **Cycles in the gutter**: `4`, `4+` when an indexed read crossing a page takes one more,
  `2+` for branches (3 taken, 4 taken to another page). The tooltip gives the addressing
  mode, the range and the size. Select lines to see their sum in the status bar:
  `Σ 13-16 cycles · 9 bytes` — handy for raster timing. Zero page or absolute follows the
  value of the constants the file defines (`zp = $fb`); labels of code count as absolute.
- **Hover**:
  - on an instruction: every addressing mode with its opcode, size and cycles (the line's
    mode in bold) and the flags it changes;
  - on a number or constant: hex, decimal and binary, what lives there on a C64 (`$D020`
    the border colour, `$D012` the raster line, `$FFD2` KERNAL CHROUT, `$0314` the IRQ
    vector, screen and colour RAM, SID and CIA registers) and the colour's name for 0–15;
  - on a label: its line.
- **Go to label**: F12 (*Go to Definition*) on a label or constant goes to it in the file
  (ca65's `@local` and `:+` / `:-` labels too).
- **Completion**: instructions, the assembler's directives (also right after `!` or `.`),
  the file's labels and constants.
- **C64: Build PRG** (Ctrl+Shift+B in an assembly file): saves the file if it changed, then
  `build/<name>.prg` and VICE labels next to the file (`c64_asm.output_dir`); errors and
  warnings become diagnostics (squiggles, F8, Problems pane).
  The assembler is `c64_asm.assembler`, or picked from the file: `!to` / `!byte` → ACME,
  ca65's own directives and labels → ca65 (see [Using it with ca65](#using-it-with-ca65)),
  `BasicUpstart2` / `.pc =` / `//` comments → KickAssembler, `.cpu` / `.enc` → 64tass, else
  the first one installed (ACME, 64tass, KickAssembler; a `.s` file: ca65).
- **C64: Build and Run in VICE** (Ctrl+F5 in an assembly file): builds, then starts `x64sc`
  with the `.prg` autostarted (injected into RAM) and the labels loaded into its monitor
  (`ALT+H` / `ALT+M` in VICE). Running again closes the VICE started before.
- **Debugging** (**C64: Debug in VICE**, F5 in an assembly file):
  - F9 sets a breakpoint on the caret's line (a red dot in the gutter); breakpoints set while the program
    runs reach VICE at once.
  - The file is built, VICE starts with its binary monitor (on a free local port) and the labels, the breakpoints
    are set on the addresses of their lines (from the assembler's listing — ACME or 64tass;
    lines without code are reported), then the program autostarts.
  - When it stops, the line lights up (yellow), the **C64 Debug** pane (bottom) shows the
    registers and the NV-BDIZC flags (changed ones highlighted), the disassembly from PC
    with source lines, and a memory window (an address, or zero page / stack / screen /
    VIC-II / SID / color RAM / CIA).
  - Keys while debugging: **F5** continue, **F6** pause, **F10** step over (a JSR runs to its
    return), **F11** step into, **Shift+F11** step out (to the RTS), **Shift+F5** stop (closes
    VICE). The pane has the same buttons. They only apply in assembly files / while a C64
    session runs; elsewhere F5 … stay the editor's debugger keys.
  - **Breakpoint conditions and hit counts**: a condition in VICE's monitor grammar
    (registers `A X Y PC SP`, `RL` raster line, `CY` cycle, memory `@io:$d012`, numbers in
    hex, `== != < > <= >=`, `&&`, `||`, parentheses — checked by VICE at every hit; the plugin
    lets only those characters through, at most 80, and shows what VICE refuses) and a
    number of hits to ignore (counted by the plugin: VICE's binary monitor has no ignore
    count, so an ignored hit stops and resumes at once). The condition shows under the
    line, the hits in the pane.
  - **Watchpoints**: stop on reads, writes or execution of an address or range (an address,
    a label from the VICE labels file, a C global from ld65's debug file), with a condition
    and ignore count too. VICE stops after the instruction that made the access; the pane
    finds it in the 3 bytes before PC (its address, text, the address it accessed — through
    X, Y and zero page pointers — and read, write or read+write) and its source line. They
    are set when the program reaches its start (the `SYS` of its BASIC line): the KERNAL's
    reset writes the VIC's registers before that.
  - **Memory editor**: click a byte while stopped, type hex, Enter: written through VICE's
    monitor (the CPU's view, I/O included); changed bytes since the last stop lit; go to an
    address or label; PETSCII or screen code text.
  - **Screen and VIC state**: the picture is drawn in the debugger backend (another
    process) from at most ~10 K of memory: text (standard, multicolour, extended
    background) and bitmap (hires, multicolour) modes, scroll, 24 rows / 38 columns, the
    border, sprites (multicolour, expanded, behind the foreground); the page gets 384 × 272
    palette indices, checked, and draws them on a canvas. It is memory as it is at the stop,
    not a raster emulation: splits and mid-frame changes do not show.
  - **Cycles** (off by default, `c64_asm.cycle_counter`): VICE's stopwatch through its text
    monitor (`-remotemonitor` on a second free port of 127.0.0.1, read only while the CPU is
    stopped). VICE's binary monitor has no cycle counter (only the raster line and cycle),
    so the count needs the text monitor, which has no password and can write files: it is
    opened only while a debug session runs and only when you turn the setting on.
- **Sprite editor** (**C64: Sprite Editor**): a 24 × 21 grid, hires or multicolor (12 × 21
  double-wide pixels with the $D025 / sprite / $D026 colours), the C64 palette, clear /
  invert / flip / shift and a preview. Select the `!byte` / `.byte` lines of a sprite (63
  bytes) to edit it; **Into code** writes it back — one row per line, in binary, so the shape
  shows in the source (`!byte` for ACME, `.byte` for 64tass / KickAssembler / ca65).
- **Charset editor** (**C64: Edit Charset at Caret**, pane **C64 Charset**): 256
  characters of 8 x 8, hires or multicolor; paint, clear, invert, flip, rotate, roll,
  copy / paste, undo; start from the ROM's upper / lower case set or a blank one. Reads
  the run of byte lines at the caret (label lines and comments may sit between them;
  literal values only: `$3c`, `%00111100`, `0x3c`, `60`) or the C array there, and
  writes it back into the same place in the block's own directive, number format and
  values a line, with its comments. The ROM set is read from your VICE install, next to
  the emulator `c64_asm.vice` names (user settings only, found on PATH):
  `share/vice/C64/chargen-901225-01.bin` (Homebrew, Linux, the macOS app), `C64/chargen`
  (the Windows zip) and the like. It is never copied into the plugin; without it the
  editors offer a blank set (some Linux packages leave the ROMs out). It is looked for
  again when `c64_asm.vice` changes and each time an editor opens while none was found,
  so installing VICE needs no restart.
- **PETSCII screen editor** (**C64: Edit Screen at Caret**, pane **C64 Screen**): 40 × 25
  screen codes with a colour each, border and background, drawn with the ROM's set or the
  charset editor's; draw, colour, text, line, rectangle, fill, select / copy / paste,
  undo. A screen block is 1000 screen codes, then 1000 colours, then the border and
  background colour (2002 bytes): one run of byte lines, two runs with a label between
  (`screen` and `screen_colors`), or two C arrays declared one after the other; 1000 or
  2000 bytes are read too (an assembly block of 1000 gets the colours, border and
  background added when written back).
- **C64: Insert New Charset / Screen**: a blank set, the ROM's upper or lower case set,
  or a blank screen above the caret's line, labelled (`charset`, `screen`; a free name
  when taken) in the file's syntax or as C arrays, then opened in its editor.
- **Disk images** (**C64: Build Disk Image (.d64)**): builds the `.prg` and writes
  `<name>.d64` next to the `.prg` with the program on it (VICE's `c1541`); `LOAD"<name>",8,1`. The
  example's disk, as `c1541 -attach build/main.d64 -list` shows it:

  ```
  0 "main            " 01 2a
  1    "main"             prg
  663 blocks free.
  ```

A small ACME example:

```asm
!to "border.prg", cbm
*= $0801
!byte $0c,$08,$0a,$00,$9e,$32,$30,$36,$31,$00,$00,$00   ; 10 SYS 2061

BORDER = $d020
start   inc BORDER
        jmp start
```

## Commands

| Command | What it does |
|---|---|
| **C64: Build PRG** (`c64_asm.build`) | Assemble the current file into a `.prg` |
| **C64: Build and Run in VICE** (`c64_asm.run`) | Assemble and run it in VICE |
| **C64: Toggle Cycle Counts** (`c64_asm.toggle_cycles`) | Show or hide the cycles in the gutter |
| **C64: Debug in VICE** (`c64_asm.debug`) | F5: build and debug (continue when stopped) |
| **C64: Toggle Breakpoint** (`c64_asm.toggle_breakpoint`) | F9: a breakpoint on the caret's line |
| **C64: Pause** (`c64_asm.pause`) | F6 |
| **C64: Step Over** (`c64_asm.step_over`) | F10 (a C line in a C program) |
| **C64: Step Into** (`c64_asm.step_into`) | F11 (the next C line, into calls) |
| **C64: Step Out** (`c64_asm.step_out`) | Shift+F11 (until the C function returns) |
| **C64: Stop Debugging** (`c64_asm.stop_debug`) | Shift+F5: stop and close VICE |
| **C64: Toggle Debug Pane** (`c64_asm.toggle_debug_pane`) | Show or hide the C64 Debug pane |
| **C64: Add Watchpoint** (`c64_asm.add_watchpoint`) | Stop on a read, write or execution of the address, range, label or C variable at the caret (or typed in the pane) |
| **C64: Breakpoint Condition and Hit Count** (`c64_asm.edit_breakpoint`) | A condition and hits to ignore for the caret line's breakpoint (in the pane) |
| **C64: Run to Cursor (Count Cycles)** (`c64_asm.run_to_cursor`) | Ctrl+F10 while stopped: run to the caret's line, show the cycles it took |
| **C64: Show Screen and VIC State** (`c64_asm.show_screen`) | The Debug pane's Screen tab |
| **C64: Sprite Editor** (`c64_asm.sprite_editor`) | Edit the selected sprite, or draw a new one |
| **C64: Edit Charset at Caret** (`c64_asm.edit_charset`) | The character set at the caret in the charset editor |
| **C64: Edit Screen at Caret** (`c64_asm.edit_screen`) | The screen at the caret in the PETSCII screen editor |
| **C64: Insert New Charset / Screen** (`c64_asm.insert_gfx`) | A new character set (blank or the ROM's) or screen at the caret |
| **C64: Build Disk Image (.d64)** (`c64_asm.build_disk`) | The program on a `.d64` |
| **C64: Step Instruction** (`c64_asm.step_instruction`) | Ctrl+F11: one instruction (in C programs too) |
| **C64: Set Up C Project** (`c64_asm.setup_c_project`) | `compile_flags.txt` and `.clangd` for clangd (asks before replacing one) |
| **C64: New C Program** (`c64_asm.new_c_program`) | A starter `main.c` |
| **C64: Show 6502 Code** (`c64_asm.show_c_code`) | Ctrl+K, 6 in a C64 `.c` file: cc65's 6502 code of the file next to it, with cycles per instruction, C line and function |
| **C64: Renumber BASIC** (`c64_asm.renumber_basic`) | Renumber a `.bas` file and every jump in it (start and step asked; one undo) |
| **C64: Find BASIC References** (`c64_asm.basic_references`) | Shift+F12 in a BASIC file: the lines that jump to the caret's line or label |
| **C64: Go to BASIC Line** (`c64_asm.goto_basic_line`) | Pick a BASIC line by its number (a `.sbas` file: its generated lines) |
| **C64: Open BASIC PRG as Listing** (`c64_asm.open_basic_prg`) | A BASIC `.prg` as a listing in a new tab |
| **C64: Show Generated BASIC** (`c64_asm.show_generated_basic`) | Ctrl+K, B in a `.sbas` file: the numbered BASIC it compiles to, next to it |

## Settings

| Setting | Default | What it does |
|---|---|---|
| `c64_asm.assembler` | `"auto"` | `acme`, `64tass`, `kickass`, `ca65` or `auto` (from the file's syntax; a `.s` file next to `.c` files is always ca65) |
| `c64_asm.acme` | `"acme"` | The ACME program (user settings only, like the other program settings) |
| `c64_asm.tass` | `"64tass"` | The 64tass program |
| `c64_asm.kickass_jar` | `""` | KickAss.jar |
| `c64_asm.java` | `"java"` | Java for KickAssembler |
| `c64_asm.output_dir` | `"build"` | Where the `.prg`, labels, listing and `.d64` go, relative to the file's folder; a project's value must stay inside that folder, only your user settings may name another one |
| `c64_asm.extra_args` | `[]` | More assembler arguments, e.g. `["-DDEBUG=1"]` |
| `c64_asm.vice` | `"x64sc"` | The emulator |
| `c64_asm.vice_args` | `[]` | More VICE arguments. VICE runs at 100 % speed (the plugin passes `+warp +autostart-warp`); `["-warp"]` turns warp mode on, `["-autostart-warp"]` only for the load |
| `c64_asm.restart_vice` | `true` | Close the VICE started before when running again |
| `c64_asm.monitor_port` | `0` | The port of VICE's binary monitor while debugging (127.0.0.1); `0` picks a free port at each start, a port in use is reported (no attaching to another VICE); user settings only |
| `c64_asm.cycle_counter` | `false` | Count the cycles between stops (VICE's stopwatch through its text monitor). Turning it on opens VICE's text monitor on a second free port of 127.0.0.1 for the length of each debug session: it has no password and has commands that write files, and any program on this computer can connect to it meanwhile; user settings only |
| `c64_asm.c1541` | `"c1541"` | VICE's disk tool (for `.d64` images) |
| `c64_asm.cl65` | `"cl65"` | cc65's `cl65`; `cc65`, `ca65` and `ld65` are run from its folder (user settings only) |
| `c64_asm.cc65_args` | `[]` | More cc65 arguments, e.g. `["-DDEBUG=1"]` (user settings only) |
| `c64_asm.ld65_args` | `[]` | More ld65 arguments, e.g. `["-C", "/full/path/my.cfg"]` (user settings only; a pure ca65 program uses this configuration instead of `c64-asm.cfg`) |
| `c64_asm.cc65_optimize` | `"-O"` | `-O`, `-Oi`, `-Or`, `-Os`, combined (`-Oirs`), or `none` (the most exact stepping); the 6502 Code pane starts with it and picks its own |
| `c64_asm.c_files` | `"auto"` | Which C files get the keys, hover and completion: `auto`, `always`, `never` |
| `c64_asm.c_check_on_save` | `true` | Run cc65 on a saved C file and show its messages (user settings only; only in a trusted folder: Untitled 3000 0.6.0 or later) |
| `c64_asm.basic_files` | `"auto"` | Which `.bas` files are C64 BASIC: `auto` (a folder with other C64 files, or a petcat control code in the file), `always`, `never`; `.sbas` files always are |
| `c64_asm.basic_tokenizer` | `"builtin"` | `builtin` (the plugin's tokenizer, no tool) or `petcat` (VICE's `petcat -w2`); user settings only |
| `c64_asm.petcat` | `"petcat"` | VICE's petcat, for `basic_tokenizer` = `petcat` (a name on PATH or a full path); user settings only |
| `c64_asm.basic_start` | `10` | Structured BASIC: the first generated line number |
| `c64_asm.basic_step` | `10` | Structured BASIC: the step between generated line numbers |
| `c64_asm.basic_pack` | `true` | Structured BASIC: join several source lines into one numbered line (up to 80 characters); `false`: one per source line |
| `c64_asm.basic_strip_rem` | `false` | Structured BASIC: leave `REM` out of the generated BASIC (`'` comments always are) |
| `c64_asm.colors` | `true` | Colour the code |
| `c64_asm.show_cycles` | `true` | Cycles in the gutter |

## Not yet

C: **local variables and parameters** are not shown (cc65 keeps them on its own software
stack, which the debug file does not describe well enough to read them reliably), nor are
the C types of the globals (cc65 2.18 writes none for them: values are shown as numbers or
bytes); only the C64 target (`-t c64`; no C128 / VIC-20); cc65 is a C89 compiler with some
C99 (no `float`, `int` is 16 bits — clangd assumes a 32-bit `int`, so a few of its warnings
do not apply); with optimisation (`c64_asm.cc65_optimize`) cc65 may merge or move the code
of lines, so a breakpoint or a step can land on a neighbouring line (`none` maps them most
exactly); a breakpoint on a `for` line stops at its first part only (the initialisation).

The 6502 Code pane: the cycles are per instruction as written (no simulation of loops or
of which branch is taken), cc65's runtime routines count as the call only, and only `.c`
files are shown (a header's code shows where a `.c` file uses it, without a line). ca65:
macros are not expanded (their lines get no cycles), `.include`d files are not read for
labels, go to label stays in the file, and `.proc` scopes do not hide names (`main::x` is
not resolved).

BASIC: only BASIC V2 (no BASIC 7.0 / Simons' BASIC keywords); the variables view shows the
first 12 elements of an array and 40 characters of a string; there is no step out in
BASIC; a stop shows the line about to run, not the statement within a packed line; a
breakpoint on a BASIC line takes hits to ignore but no condition. Two breakpoints whose
source lines land in the same BASIC line (a structured file packs several statements into
one) are one stop: only the topmost of them counts hits and uses its hits to ignore. A
structured file's `ON … GOSUB` / `GOSUB` targets must be labels; `RESTORE` cannot go to a
line in BASIC V2.

Debugging KickAssembler programs (no listing of addresses per line: Run works), register
edits from the pane, macro expansion and the undocumented opcodes. The charset and screen
editors read data in the source only (not `!binary` / `.incbin` files), literal values
only, and the screen editor has no multicolor or extended background colour mode; there is
no bitmap (Koala) import yet. The Screen tab is drawn while the program is stopped only (no
live view while it runs), from memory as it is then (no raster splits); a watchpoint's
instruction is found in the 3 bytes before PC, so an access by an interrupt that came in
between shows as "the instruction before". Cycle counts are per instruction; loops are summed
by selecting them. The editor's own Debug panes are for its debug adapters, which plugins
cannot add, so the C64 debugger has its own pane and keys.

## How it works

`opcodes.py` holds the 151 documented opcodes (modes, sizes, cycles, page-crossing
penalties, flags), `c64map.py` the memory map, `parse.py` reads lines (labels,
instructions and modes, directives, constants, comments) without assembling, and
`assemblers.py` builds the command lines and reads the messages, `listing.py` maps source
lines to addresses, `disasm.py` disassembles, `sprite.py` reads and writes sprites and the
`c1541` command, `gfx.py` finds, reads and writes charset and screen blocks (each
dialect and C) and VICE's ROM, `gfxpanes.py` is the editor side of the charset and screen
editors and `web/charset.*`, `web/screen.*` and `web/gfx_logic.js` (the pure drawing
helpers) their pages. For C: `cc65.py` finds the suite and its library folder, plans the
build's steps and reads the messages, `dbgfile.py` reads ld65's debug file (C and assembly
lines, functions, variables), `cheaders.py` indexes the installed headers, `csupport.py`
is the editor side, and the backend's `cstep.py` steps by C lines. The 6502 Code pane:
`cgen.py` runs cc65 on the buffer (killable, capped) and reads its assembly into rows with
C lines, cycles and sums, `cview.py` is the preview provider and `web/cview.*` its page. BASIC: `basic.py` tokenizes, lists, renumbers and checks BASIC V2 (pure Python, the BASIC
ROM's own rules), `sbasic.py` compiles structured BASIC into numbered BASIC with a source
map, `basicvars.py` decodes the variables from memory (MFLPT floats, integers, strings,
arrays), `basicsupport.py` is the editor side and `web/basgen.*` / `web/renumber.*` its
pages; the backend stops on BASIC lines with VICE checkpoints on the ROM's line loop
(`$A7D8`) conditioned on CURLIN, and on errors at `$A437`. The debugger backend (`dbg_backend/`, `env: "plugin"`, standard library
only) talks to VICE's binary monitor (`vicemon.py`: checkpoints with conditions, memory
get / set), reads the stopwatch from VICE's text monitor (`textmon.py`), draws the screen
(`vic.py`) and sends the stops as notifications (with the checkpoints hit; it counts the
ignored hits); `debugger.py` is the editor side, `watch.py` its watchpoint expressions,
labels and the access a watchpoint stopped for. The editor side uses
highlights, margin markers, a status field, hover, definition, completion and preview
providers and diagnostics. Only `untitled3000.api` and the standard library are imported.

## Tests

`tests/c64_asm/`: the opcode table and memory map, the line reader, the assemblers' command
lines and messages, the glue on a fake editor (with a stand-in assembler and VICE), the
install checks; for C the build plan, cc65's messages, the debug file (a checked-in one and
one cl65 writes when cc65 is installed), the header index and C stepping on a fake 6502;
the 6502 Code pane's reader of cc65's assembly, cycle sums and runtime names, its compile
with a stand-in cc65 (cancelled, timed out) and the pane on a fake editor; ca65's
detection, syntax, go to label, build plan and its debugging; the charset and screen
blocks per dialect and in C (round trips, CRLF, pathological inputs), the ROM lookup
(with a stand-in ROM file), the panes on a fake editor (bad messages ignored) and their
page helpers under node; the debugger's extras (checkpoint and condition encoding,
condition checks, ignored hits, the stopwatch, the VIC decoding and the screen drawn from
synthetic memory, watchpoint expressions and the access found, the pane's messages
checked). With ACME / 64tass / cc65 and VICE installed, real builds and debug sessions run
too (the pane's compile, a pure ca65 program and a breakpoint in a C program's `.s` file
among them; a write watchpoint on $D020, a conditional breakpoint, ignored hits, memory set
changing the border, the screen showing HELLO, the cycles between stops; skipped
otherwise). BASIC:
the tokenizer, listing, renumbering and checks, the structured compiler, the variable
decoder, and the editor side on a fake editor; with petcat installed the tokenizer is
compared byte for byte with `petcat -w2` and the listing with `petcat -2`; with VICE a
BASIC program runs, stops on a BASIC line and on an error, steps and shows its variables.
`uv run pytest tests/c64_asm`.
