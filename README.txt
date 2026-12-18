QUILL OS INSTALLER AND CONFIGURATION  (version 1.6)
=====================================================
A small window for installing and updating Quill OS.  Not part of Quill OS itself - it is a normal Windows program.

START IT
  * launch.bat   runs it with Python (no building needed; no console window).
  * build.bat    makes dist\QuillSetup.exe (needs Python + PyInstaller).  If it fails in your folder, use launch.bat.
  Keep QuillSetup OUTSIDE the QuillOS folder (it deletes that folder when you update).  Needs Python with tkinter
  (the normal python.org installer includes it).

THE WINDOW
  Top      Back / Forward / Up, an editable path box (Enter goes there; Ctrl+L selects it) and Open in Explorer.  Under it is a
           clickable address bar (C:\ > Users > me > Documents): click any part to jump there.
  Left     A folder tree like Explorer's navigation pane: Quick access (Home, Desktop, Documents, Downloads, your Quill OS
           folder) and every drive (USB drives are marked "USB / removable").  Click the little arrows to open folders; click a folder to show it.
  List     Double-click a folder to open it, a .zip to extract it (opens Extract to).  Ctrl / Shift click selects several items; Ctrl+A all.
           Backspace = up, F5 = refresh, right-click = menu.
  Files    One row of buttons under the list: Copy, Cut, Paste | Move to, Extract to | More (Copy folder path, Copy item
           path, Show in Explorer).  The same commands are in the right-click menu.  Copy / Cut / Paste (Ctrl+C / X / V) work on all selected files and folders and paste into the folder you
           are looking at.  Move to opens the same folder window for the destination and moves the selection there.
           Extract to asks where to unzip the selected .zip file(s) with an Explorer-style folder window (back / forward /
           up, address bar, folder tree, New folder, or type a path).  It remembers the last folder you used.  A zip that
           contains one folder, like QuillOS.zip, gives that folder; loose files get a folder named after the zip.  A
           tick box decides whether the .zip goes to the Recycle Bin afterwards.  Copy folder path / Copy item path put the path(s) on the Windows clipboard
           (several selected items = one per line).
           Copying, moving and deleting use Windows Explorer's own engine (its progress and "replace?" windows); zip
           files are unpacked with Explorer's extractor.
  Quill    Boot Quill OS        starts QuillOS.exe.  Quill OS then opens a window asking where to boot (Terminal or Kernel).
           Build Quill OS       opens build.bat from the Quill OS folder in its own window.
           Disk size            changes the size of the Quill OS virtual disk (1 - 128 MB).  If Quill OS is closed the size is
                                written into the disk image (a copy of the old disk is kept as quillos.disk.bak).  If Quill OS
                                is open it is told instead: it applies the size and shows a box saying the disk size has
                                changed and the system must be restarted (never a kernel panic).  The size cannot be smaller
                                than the data stored.
           System folder        opens the core system folder (osimage\system inside the Quill OS folder) in Explorer, but
                                only after a warning window: it names the folder, says you are responsible for any damage if
                                its files are changed, and warns not to install or save any files there (they could be malware).
                                You must tick "I understand" before Open folder works.  Cancel is the default.
           Delete Quill OS folder   (bold red, in its own row below) moves the Quill OS folder to the Recycle Bin (so you can undo it).  It only deletes a
                                folder that really is Quill OS (has quillos.py and an osimage folder), never a drive.
                                Your Quill OS accounts and files are NOT deleted - they live in %APPDATA%\QuillOS.
  The "Folder" line in the Quill OS box shows which folder its buttons use.  It is found automatically (next to this tool, in
  Documents\Quill ...); to change it, open the folder in the list and press "Use this folder".

UPDATING QUILL OS (the usual steps)
  1. Close Quill OS.   2. Delete Quill OS folder.   3. Put the new QuillOS.zip in the folder you are looking at, select
  it and press Extract zip.   4. Build Quill OS (or just use launch.bat inside it), then Boot Quill OS (there are no shortcuts any more).

NOTES
  * Settings are kept in %APPDATA%\QuillSetup\config.json.
  * Tested on Linux with a stand-in for the window and Windows file engine; the real Windows parts (Explorer copy / move /
    delete, zip extraction, drive list, starting programs) could not be tested here - tell me if anything misbehaves.

Update 1.1
----------
- Build Quill OS now opens their .bat file as Administrator (Windows asks you to confirm).
- After a zip is extracted it is moved to the Recycle Bin, and the .quillsetup_extracting work folder is always removed.
- Fixed the KERNEL PANIC when booting Quill OS from the Installer: the Installer passed its own PyInstaller
  settings on to QuillOS.exe, so it could not find its files. Programs started from the Installer now get a clean environment.
  (Update Quill OS to 2.5 as well - it also looks for its files next to itself if that happens.)

Update 1.2
----------
- Boot Quill OS always starts C:\Users\<your Windows user>\OneDrive\Documents\Quill\QuillOS\dist\QuillOS.exe.
- Build Quill OS always runs C:\Users\<your Windows user>\OneDrive\Documents\Quill\QuillOS\build.bat (as Administrator).
  If a file is missing, the Installer shows the exact path it looked for.

Update 1.4
----------
- "Extract zip" is now "Extract to": you choose the destination folder in an Explorer-style window (Back / Forward / Up,
  clickable address bar, folder tree, a list of folders with files dimmed, New folder, and an address box to type or paste a
  path).  It shows exactly which folder will be created, remembers your last destination and has a tick box for sending the
  .zip to the Recycle Bin.  The same window is used by Move to
- Easier navigation in the main window: a folder tree on the left (Quick access + every drive), Back / Fwd buttons,
  and a clickable address bar, in addition to typing a path.

Update 1.5
----------
- Quill OS no longer has a Desktop shortcut: Booting is done from this Installer (Boot Quill OS).
- "Build shortcuts" is now "Remove shortcuts": it finds old "Quill OS.lnk" files on the Desktop and in the Start Menu and
  removes them after you confirm.
- When Quill OS boots (Quill OS 4.0), a window asks where to boot to: Terminal or Kernel. Cancel closes Quill OS.

Update 1.7
----------
- The Quill Compiler button is gone (the compiler is part of Quill OS now: type  comp  in its Terminal or press Alt+C in the Editor).
- New System folder button: opens Quill OS's core system folder in Explorer after a warning. The warning shows the exact folder,
  says you are responsible for any damage if the files are tampered with, and warns never to install or save files there as they
  could be malware. Open folder stays disabled until you tick "I understand the risks..."; Cancel is the default button.
- Delete Quill OS folder is now bold red and sits in its own row under a line, with a note that accounts and files are kept.
- Tidier Quill OS box: Boot Quill OS (bold), Build Quill OS, Disk size and System folder are four equal-width buttons in one row.
- No more trailing dots: Move to, Extract to, Disk size and the status messages no longer end in "...". Long text (the folder
  path, notes, the status line) now wraps onto the next line instead of being cut off.

Update 1.6
----------
- The Remove shortcuts button is gone (Quill OS has no shortcuts any more).
- Tidier window: the drive drop-down is gone (the folder tree on the left already lists every drive and the quick places);
  Back / Forward / Up and the path box share one row; the seven file buttons became one slim row (Copy, Cut, Paste | Move to...,
  Extract to... | More); the Quill buttons sit in one "Quill OS" box with the folder line above them: Boot Quill OS (bold),
  Quill Compiler, Build Quill OS, Disk size..., and Delete Quill OS folder on its own at the right.

