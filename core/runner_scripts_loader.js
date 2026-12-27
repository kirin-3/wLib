// SPDX-License-Identifier: GPL-3.0-or-later
// Loads scripts of the RPG Maker Linux runner when an MV or MZ game starts.
//
// The runner injects this file at the end of the page, in place of its own
// `injectjsend.js` (core/runner_scripts.py). WLIB_RUNNER_SCRIPTS holds the ids.
// It must run in NW.js 0.31 (Chromium 66), so no newer syntax.
(function () {
  'use strict'

  if (typeof require !== 'function' || typeof process === 'undefined') return

  const fs = require('fs')
  const path = require('path')
  const base = (process.env.mainfd || path.join(process.env.HOME || '', 'desktopapps')).trim()
  const patches = path.join(base, 'nwjs', 'nwjs', 'packagefiles', 'jspatches')

  // The order of core/runner_scripts.py. `plugins`: names in the plugin list of
  // a game that already has the script; `present`: what the script leaves behind.
  const SCRIPTS = [
    {
      id: 'cheat_menu',
      file: 'CheatMenu_EmerladCoder.js',
      plugins: ['cheat_menu', 'cheatmenu_emerladcoder'],
      present: function () { return typeof window.Cheat_Menu !== 'undefined' },
    },
    {
      id: 'cheat_buttons',
      file: 'cheatbuttons.js',
      plugins: ['cheatbuttons'],
      present: function () { return !!document.getElementById('setGoldButton') },
    },
    {
      id: 'message_skip',
      file: 'UTA_MessageSkipMZ.js',
      plugins: ['uta_messageskipmz', 'uta_messageskip'],
      present: function () { return !!(window.utakata && window.utakata.MessageSkip) },
      settings: { UTA_MessageSkipMZ: { assignKeyCodes: '["control"]' } },
    },
    {
      id: 'text_hooker',
      file: 'Clipboard_llule.js',
      plugins: ['clipboard_llule'],
      present: function () { return typeof window.ClipLogerOnStart !== 'undefined' },
    },
    {
      id: 'save_slots',
      file: '500slotsCustomizeMaxSaveFile.js',
      plugins: ['customizemaxsavefile', '500slotscustomizemaxsavefile'],
      present: function () { return false },
      settings: { CustomizeMaxSaveFile: { SaveFileNumber: '500' } },
      // In MZ it makes the save list null after the first save.
      mvOnly: true,
    },
  ]

  // An error in a script must not reach the game: its own handler for error
  // events stops the game. This listener is there before the game adds one.
  let running = ''
  let failed = false
  window.addEventListener('error', function (event) {
    if (!running) return
    failed = true
    event.stopImmediatePropagation()
    event.preventDefault()
    console.error('wLib: the script ' + running + ' failed: ' + event.message)
  }, true)

  // A script element runs its text at once, in the page's own scope.
  function runFile(name, file) {
    running = name
    failed = false
    try {
      const element = document.createElement('script')
      element.text = fs.readFileSync(file, 'utf8') + '\n//# sourceURL=' + path.basename(file)
      const parent = document.head || document.documentElement
      parent.appendChild(element)
      parent.removeChild(element)
    } catch (error) {
      failed = true
      console.error('wLib: could not load ' + name + ': ' + error)
    } finally {
      running = ''
    }
    return !failed
  }

  // The runner's own script first, so its F10 menu keeps working.
  runFile('injectjsend.js', path.join(patches, 'injectjsend.js'))

  // A window that the game opened. The opener alone says nothing: in old
  // versions the main window has one too, a hidden page of NW.js.
  function isChildOfGame() {
    try {
      return !!window.opener && typeof window.opener.SceneManager !== 'undefined'
    } catch (error) {
      return true
    }
  }

  if (window !== window.top || isChildOfGame()) return
  const wanted = (process.env.WLIB_RUNNER_SCRIPTS || '').split(',')
  const chosen = SCRIPTS.filter(function (script) { return wanted.indexOf(script.id) !== -1 })
  if (!chosen.length) return

  function inPluginList(names) {
    const plugins = window.$plugins
    if (!Array.isArray(plugins)) return false
    return plugins.some(function (plugin) {
      if (!plugin || !plugin.status) return false
      const name = String(plugin.name || '').split('/').pop().toLowerCase()
      return names.indexOf(name) !== -1
    })
  }

  function load(script, engine) {
    if (script.mvOnly && engine !== 'MV') {
      console.log('wLib: skipped ' + script.id + ': only for RPG Maker MV')
      return
    }
    if (inPluginList(script.plugins) || script.present()) {
      console.log('wLib: skipped ' + script.id + ': the game already has it')
      return
    }
    const original = PluginManager.parameters
    PluginManager.parameters = function (name) {
      const own = script.settings && script.settings[name]
      return own || original.apply(this, arguments)
    }
    try {
      if (runFile(script.id, path.join(patches, 'js-scripts', script.file))) {
        console.log('wLib: loaded ' + script.id)
      }
    } finally {
      PluginManager.parameters = original
    }
  }

  const timer = setInterval(function () {
    if (typeof Utils === 'undefined' || !Utils.RPGMAKER_NAME) return
    const engine = Utils.RPGMAKER_NAME
    if (engine !== 'MV' && engine !== 'MZ') {
      clearInterval(timer)
      return
    }
    // The scripts change classes and data that exist from the first scene on.
    if (typeof SceneManager === 'undefined' || !SceneManager._scene) return
    clearInterval(timer)
    chosen.forEach(function (script) {
      try {
        load(script, engine)
      } catch (error) {
        console.error('wLib: could not load ' + script.id + ': ' + error)
      }
    })
  }, 50)
})()
