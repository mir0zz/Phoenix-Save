"""Build script for Phoenix Save using PyInstaller."""

import PyInstaller.__main__

PyInstaller.__main__.run([
    'main.py',
    '--noconfirm',
    '--onedir',
    '--windowed',
    '--noupx',
    '--name', 'PhoenixSave',
    '--version-file', 'version_info.txt',
    '--hidden-import', 'preview_editor',
    '--hidden-import', 'vlc',
    '--hidden-import', 'uuid',
    '--hidden-import', 'json',
    '--hidden-import', 'subprocess',
    '--hidden-import', 'random',
    '--hidden-import', 'pathlib',
    '--hidden-import', 'threading',
    '--hidden-import', 'traceback',
    '--hidden-import', 'urllib.request',
    '--hidden-import', 'shutil',
    '--hidden-import', 'tkinter',
    '--hidden-import', 'tkinter.messagebox',
    '--hidden-import', 'packaging',
    '--add-data', 'ffmpeg;ffmpeg',
    '--add-data', 'yt-dlp.exe;.',
    '--add-data', 'preview_editor.py;.',
])