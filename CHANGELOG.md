# Changelog

Every published version is final. Edits after a release go under the next version.

## [Unreleased]

## [0.1.0] - 2026-12-22
First versioned release with installer.
- `IMM-Setup-v0.1.0.exe` installer (plus a manual zip with `Install IMM.cmd`): checks pyRevit exists, copies IMM.extension into pyRevit's user folder, registers the folder in pyRevit's extension paths, keeps your saved data, backs up the previous install.
- Update check: once a day Revit quietly asks GitHub for a newer release and offers to download and run the installer. Silent when offline.
- Worksets: filters can use family type parameters and a link's Shared Site, and Review shows each move as from/to with columns that fit the window.
- Includes everything built so far: DWG tools, Bubble Control, Find & Replace, Section Box, View/VV tools, Worksets panel.
