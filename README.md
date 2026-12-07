# MTKClient Windows Installer

<a href="https://github.com/codefl0w/mtkclient-windows-installer/releases/latest">
  <img width="256" height="256" alt="logo_512" src="https://github.com/user-attachments/assets/c1cfa62d-f3d1-4527-a90e-253ea466d2fb" />
</a>

[![badge](https://codefl0w.xyz/gh-boards/out/codefl0w/badge/mtkclient-windows-installer/badge_downloads.svg)](https://github.com/codefl0w/mtkclient-windows-installer/releases/latest)
![badge](https://codefl0w.xyz/gh-boards/out/codefl0w/badge/mtkclient-windows-installer/badge_stars.svg)
![badge](https://codefl0w.xyz/gh-boards/out/codefl0w/badge/mtkclient-windows-installer/badge_forks.svg)
![badge](https://codefl0w.xyz/gh-boards/out/codefl0w/badge/mtkclient-windows-installer/badge_license.svg)
![badge](https://codefl0w.xyz/gh-boards/out/codefl0w/badge/mtkclient-windows-installer/badge_workflow_latest.svg)

Fully automated installer for MTKClient on Windows built with Python. Automatically installs all required dependencies for MTKClient [based on the official guide.](https://github.com/bkerler/mtkclient/blob/main/README-WINDOWS.md)

MTKClient is the work of [bkerler](https://github.com/bkerler) and all of its contributors and is licensed under GNU GPL v3. This tool was built after bkerler's approval, including the usage of the installer icon.

# Usage

This is a GUI where you just click "Start Installation" and wait. If something goes wrong, the logs will show it.

<img width="980" height="760" alt="mtkclient_installer_WCh2kYWo3c" src="https://github.com/user-attachments/assets/38c21580-157a-4118-95de-d1a6180c5941" />


# Troubleshooting

UsbDk may not properly work right after the installation. If MTKClient doesn't see your device after a successful installation, try rebooting your system. 

If you face any installer-related errors, copy the debug log (or grab the `.log` file from `%TEMP%`) and create an issue here. Do NOT create an issue on the MTKClient repository.

# Build

```cmd
# install requirements
python -m pip install -r requirements.txt

# recommended
python build.py

# or directly with PyInstaller
pyinstaller --onefile --uac-admin --hide-console hide-early --add-data "res;res" -i res/icon.ico --name mtkclient_installer mtkclient_installer.py
```

# Donations

I'm always up for a coffee. However, please consider supporting MTKClient itself directly if you're interested in the low-level side of things. If you still have a few bucks to spare, thanks a lot for any amount.

<a href="https://buymeacoffee.com/fl0w" target="_blank" rel="noopener noreferrer">
  <img width="350" alt="yellow-button" src="https://github.com/user-attachments/assets/2e6d44c8-9640-4cb3-bcc8-989595d6b7e9"/>
</a>

