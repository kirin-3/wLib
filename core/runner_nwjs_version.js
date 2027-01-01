// SPDX-License-Identifier: GPL-3.0-or-later
// Lets a game that compares NW.js versions as text accept NW.js 0.100 and later.
//
// As text, "0.112.0" is lower than "0.13.0", so SRD_GameUpgrade takes the path
// for an old NW.js and the game stays black. The runner runs this file before
// the page's own scripts (core/runner_scripts.py), in games that need it.
// It must run in NW.js 0.31 (Chromium 66), so no newer syntax.
(function () {
  'use strict'

  if (typeof process === 'undefined' || !process.env.WLIB_NWJS_VERSION_FIX) return

  const version = process.versions['node-webkit']
  if (!/^0\.1[0-2]\d\./.test(version)) return
  const versions = Object.assign({}, process.versions, { 'node-webkit': '0.99.0' })
  Object.defineProperty(process, 'versions', { value: versions, configurable: true, enumerable: true })
  console.log('wLib: the game sees NW.js ' + version + ' as 0.99.0')
})();
