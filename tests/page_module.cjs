// SPDX-License-Identifier: GPL-3.0-or-later
// Loads a TypeScript module of the page with everything that it imports, for the tests that build
// one component with stubs. The path starts in ui/, where these tests run.
const fs = require("node:fs");
const path = require("node:path");
const ts = require(path.resolve("node_modules/typescript"));

const loaded = new Map();
const pageModule = (file) => {
  const full = path.resolve(file);
  if (full.endsWith(".json")) return JSON.parse(fs.readFileSync(full, "utf8"));
  if (loaded.has(full)) return loaded.get(full);
  const exports = {};
  loaded.set(full, exports);
  const { outputText } = ts.transpileModule(fs.readFileSync(full, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS } });
  new Function("require", "exports", outputText.replaceAll("import.meta.env", "undefined"))(
    (name) => (name.startsWith(".") ? pageModule(path.resolve(path.dirname(full), name)) : require(path.resolve("node_modules", name))),
    exports,
  );
  return exports;
};
module.exports = { pageModule };
