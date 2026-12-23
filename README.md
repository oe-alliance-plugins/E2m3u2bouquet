# <p align="center">E2m3u2bouquet Plugin for Enigma2 (E²)</p>

<p align="center">
  <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet"><img alt="Repository size" src="https://img.shields.io/github/repo-size/oe-alliance-plugins/E2m3u2bouquet.svg"></a>
  <a href="https://visitorbadge.io/status?path=https://github.com/oe-alliance-plugins/E2m3u2bouquet"><img alt="Views" src="https://api.visitorbadge.io/api/visitors?path=https://github.com/oe-alliance-plugins/E2m3u2bouquet&label=Views&countColor=blue&style=flat"></a>
  <a href="https://visitorbadge.io/status?path=https://github.com/oe-alliance-plugins/E2m3u2bouquet"><img alt="Visitors today" src="https://api.visitorbadge.io/api/daily?path=https://github.com/oe-alliance-plugins/E2m3u2bouquet&label=Visitors%20Today&countColor=blue&style=flat"></a>
</p>

---

### 📦 Overview

Creates Enigma2 bouquets, picons and the EPG import sources from the m3u playlists of IPTV providers.

**Key features**
- **Providers:** several m3u playlists (web address or file) or Xtream Codes accounts, each with its own settings, set up on the receiver or in `config.xml`
- **Bouquets:** one per group, one with all channels, VOD in one bouquet or split
- **Customising:** select and sort the bouquets with the remote control, filters for channels, names and groups can be changed in an override file
- **EPG:** creates the sources for the EPG-Importer plugin and can start the import, uses the EPG of satellite channels with the same name
- **TV archive:** plays past programmes of Xtream Codes servers (catch-up)
- **Picons:** downloads the logos of the playlist
- **Update:** by hand, at the start of the receiver or on a schedule

Package: `enigma2-plugin-extensions-e2m3u2bouquet`

---

<div align="center">
<table>
  <tr>
    <td><b>🏗️ Build</b></td>
    <td>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/buildbot.yml"><img alt="Build" src="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/buildbot.yml/badge.svg"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/compile.yml"><img alt="Compile" src="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/compile.yml/badge.svg"></a>
      <br>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/pylint.yml"><img alt="Lint" src="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/pylint.yml/badge.svg"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/ruff.yml"><img alt="Ruff" src="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/ruff.yml/badge.svg"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/autotag.yml"><img alt="Autotag" src="https://github.com/oe-alliance-plugins/E2m3u2bouquet/actions/workflows/autotag.yml/badge.svg"></a>
    </td>
  </tr>
  <tr>
    <td><b>📦 Releases</b></td>
    <td>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/tags"><img alt="Latest version" src="https://img.shields.io/github/v/tag/oe-alliance-plugins/E2m3u2bouquet?label=Latest%20version&color=darkviolet"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/releases/latest"><img alt="Release date" src="https://img.shields.io/github/release-date/oe-alliance-plugins/E2m3u2bouquet?label=From&color=darkviolet"></a>
    </td>
  </tr>
  <tr>
    <td><b>📈 Activity</b></td>
    <td>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/commits"><img alt="Last commit" src="https://img.shields.io/github/last-commit/oe-alliance-plugins/E2m3u2bouquet"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/commits"><img alt="Commits per year" src="https://img.shields.io/github/commit-activity/y/oe-alliance-plugins/E2m3u2bouquet.svg?label=commits%2Fyear"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/commits"><img alt="Commits per month" src="https://img.shields.io/github/commit-activity/m/oe-alliance-plugins/E2m3u2bouquet.svg?label=commits%2Fmonth"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/graphs/contributors"><img alt="Contributors" src="https://img.shields.io/github/contributors/oe-alliance-plugins/E2m3u2bouquet?style=flat"></a>
    </td>
  </tr>
  <tr>
    <td><b>🤝 Community</b></td>
    <td>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/oe-alliance-plugins/E2m3u2bouquet?style=flat"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/forks"><img alt="Forks" src="https://img.shields.io/github/forks/oe-alliance-plugins/E2m3u2bouquet?style=flat"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/issues"><img alt="Issues" src="https://img.shields.io/github/issues/oe-alliance-plugins/E2m3u2bouquet?color=blue&style=flat"></a>
      <a href="https://github.com/oe-alliance-plugins/E2m3u2bouquet/pulls"><img alt="Pull requests welcome" src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg?style=flat"></a>
    </td>
  </tr>
  <tr>
    <td><b>🧾 Project</b></td>
    <td>
      <a href="LICENSE.txt"><img alt="License GPLv3" src="https://img.shields.io/badge/License-GPLv3-blue.svg"></a>
      <img alt="Platform Enigma2" src="https://img.shields.io/badge/Platform-Enigma2-orange.svg">
      <a href="https://python.org"><img alt="Python 3" src="https://img.shields.io/badge/Python-3.x-darkviolet.svg?style=flat"></a>
    </td>
  </tr>
</table>
</div>

---

### 📝 Change notes
##### v0.6.0
* Initial plugin release

##### v0.6.1
* Add /picon option for download path
* Show last playlist update
* Add override service service refs' option
* Add IPTV bouquet position option
* Add option download providers bouquet (for custom service refs)

##### v0.7.1
* Multi custom provider support
* Config file based setup (values can be edited in an xml file instead)
of entered using the remote
* Provider managed update system
* Fixed time schedule type
* Option for custom stream type for TV and VOD

##### v0.7.3
* Fix issue where main screen showing no text on some skins
* Add option to reset bouquets

##### v0.7.4
* Extra checking to ensure that logos are actually images
* Keep provider order from config file
* Reload bouquets after bouquet reset
* Fix bouquet top option always reverting to top

##### v0.7.5
* Changed show in extensions option to a quick launch
* Added show in main menu quick launch

##### v0.7.6
* Change 'Run' to 'Create Bouquets'
* Add additional picon save locations

##### v0.8
* Warning if EPG Importer is not detected
* Improved performace
* Option to automatically import epg after update

##### v0.8.1
* Fix issue where new providers couldn't be added

##### v0.8.2
* Fix issue with fixed time update schedule

##### v0.8.3
* Playlist parsing updates

##### v0.8.4
* Playlist parsing updates

##### v0.8.5
* Unicode fixes
* Override file fixes

##### v0.9.0
* PEP8
* improve imports
* use setup.xml
* remove legacy config

##### v0.9.2
* Fix m3u import aborting on characters that are not valid UTF-8
* Fix picon download on Python 3.13 and newer
* Fix picons missing if another name starts the same ("ITV" and "ITV2")
* Fix an update of "Sky" removing the bouquets of "Sky2"
* Separate bouquet files for groups like "Sport" and "Sport+"
* Groups from #EXTGRP lines
* Names with &amp;amp; in the playlist
* Timeouts for all downloads
* Fix creating the default config from the command line

##### v0.10.0
* Python 3 only
* Playlists on the receiver, also packed (gz, xz, zip)
* Xtream API as an alternative to the playlist, account information
* Select and sort the bouquets with the remote control
* Update a single provider
* EPG address of the playlist, time offset for the EPG
* User agent and referrer of the playlist (#EXTVLCOPT)
* Filters: duplicates, SD if available in HD, UHD, regular expression
* All bouquets of a provider in one bouquet
* Bouquet with new channels
* Service references no longer change if the playlist changes. They change once with this version: EPG and picons named after the service reference have to be created again
* Parallel download of the picons

##### v0.11.0
* Bouquets are kept if most channels are suddenly missing from the playlist or the download is incomplete
* bouquets.tv is replaced in one step, the previous file is kept as bouquets.tv.bak
* Deleting or renaming a provider also removes or renames its bouquets and EPG sources
* Fix an update of "Sky" removing the bouquets of "Sky 2"
* EPG and picon of the satellite channel with the same name
* Find the EPG of channels without a valid id by name
* Assign the EPG of a channel by hand
* Remove country and quality from the names, replace text in the names
* Warning before an account of an Xtream Codes server ends
* Enter a provider with the browser of a computer or phone (needs python3-twisted-web)
* Bouquet with keywords for the channels of all providers
* TV archive (catch-up) of Xtream Codes servers

##### v0.12.0
* The screens adapt to HD, FHD and WQHD if the skin does not contain them
* Fix a crash if an update is started while another one is running, and without the EPG Import plugin
* Fix the channel numbers of the following bouquets if channels are disabled
* Fix the override file being ignored if the name of a group contains a quotation mark
* Fix providers being lost or overwritten: names that are already used, the name "New", passwords with ]]>, a damaged config.xml
* Fix channels with two addresses, names after a space and JPG picons with CMYK colours
* Fix the EPG import not starting for providers whose name has no latin letters
* The schedule takes the summer time into account
* All messages can be translated, the log contains the messages of the update
* Less memory and faster with large playlists and override files

##### v0.12.1
* German translation completed

##### v0.12.2
* Fix the entries of the main menu not being selectable and too small in FHD and WQHD
* Fix the update of providers with picons that were added in the menu or in the browser
* Fix the bouquets of a folder being shown a second time at the top of the list, and keep the name of the bouquet list
* Accept picons whose type is stated wrongly by the server, a missing picon folder does not stop the update
* EPG of satellite channels: prefer HD, use UHD only for UHD channels
* The list of providers says when it is empty, the deletion of a provider has to be confirmed with Yes
* The status does not show the reading of the playlist by the bouquet selection any more

---

### 📜 License Information [![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)

This is free software; you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation

This plugin is released under GPLv3. See [LICENSE](https://www.gnu.org/licenses/gpl-3.0.html#license-text) for full details.

<img width="120" height="58" alt="GPLv3_Logo svg" src="https://github.com/user-attachments/assets/67d32b0a-2a44-4fa9-a972-202daf28808e" />

---

### 🙏 Credits

**🧑‍💻 Author**
- Original idea and created by **Dave Sully (suls)** and **Doug Mackay**

**Special thanks**
- All contributors and testers
- Open source community
- Enigma2 developers

---

### 🤝 Contributing & Contact

E2m3u2bouquet is created by users for users and we welcome every contribution. There are no highly paid developers. There are only users who have seen a problem and done their best to fix it. This means E2m3u2bouquet will always need the contributions of users like you. How can you get involved?

For questions or feedback, feel free and please open an issue or contribute with a Pull Request!

Pull requests are very welcome for:
- **Coding:** Developers can help by fixing a bug, adding new features, Integration improvements, Feature enhancements
- **Localization:** Translate into your native language.
- **Helping users:** Our support process relies on enthusiastic contributors like you to help others.

Your contribution is very welcome! Follow these steps:

1. 🍴 Fork this repository
2. 🔄 Create a branch for your feature
3. 💻 Make your changes
4. ✅ Commit using conventional messages
5. 📤 Push to your branch
6. 🔍 Open a Pull Request

Enjoy and help us improve it today. :)

### 🚨 Disclaimer

The project author is not responsible for how this software is used by others. It is not intended to be used for accessing or distributing copyrighted materials without authorization.
Users are solely responsible for determining the legality of their actions.

This repository has no control over the streams, links, or the legality of the content provided by the different hosts (including all mirror sites). It is the end user's responsibility to ensure the legal use of these streams, and we strongly recommend verifying that the content complies with all applicable laws, including copyright laws and regulations of your country's jurisdiction before use.

---

### 🤝 Contributing Details

For detailed contributing guidelines including testing procedures and AI policy, please see [CONTRIBUTING.md](https://github.com/oe-alliance-plugins/.github/blob/main/docs/CONTRIBUTING.md).

---

⭐️ If you find this plugin useful, please give it a star on GitHub!
Thanks! ❤️ 💞 💖 ❤️‍🔥 💗
