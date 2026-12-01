// SPDX-License-Identifier: GPL-3.0-or-later
import { confirmLeave } from "../utils/leaveGuard";
import { createRouter, createWebHashHistory } from "vue-router";
import type { RouteRecordRaw } from "vue-router";
import LibraryView from "../views/LibraryView.vue";
import DiscoverView from "../views/DiscoverView.vue";
import SettingsView from "../views/SettingsView.vue";
import ExtensionView from "../views/ExtensionView.vue";
import UpdatesView from "../views/UpdatesView.vue";
import DownloadsView from "../views/DownloadsView.vue";
import StorageView from "../views/StorageView.vue";
import LibraryBackupView from "../views/LibraryBackupView.vue";
import SyncView from "../views/SyncView.vue";
import DiagnosticsView from "../views/DiagnosticsView.vue";
import WhatsNewView from "../views/WhatsNewView.vue";

const routes: RouteRecordRaw[] = [
  { path: "/diagnostics", name: "diagnostics", component: DiagnosticsView },
  {
    path: "/",
    name: "library",
    component: LibraryView,
  },
  {
    path: "/discover",
    name: "discover",
    component: DiscoverView,
  },
  {
    path: "/updates",
    name: "updates",
    component: UpdatesView,
  },
  {
    path: "/downloads",
    name: "downloads",
    component: DownloadsView,
  },
  {
    path: "/storage",
    name: "storage",
    component: StorageView,
  },
  {
    path: "/extension",
    name: "extension",
    component: ExtensionView,
  },
  {
    path: "/import-export",
    name: "import-export",
    component: LibraryBackupView,
  },
  {
    path: "/sync",
    name: "sync",
    component: SyncView,
  },
  {
    path: "/settings",
    name: "settings",
    component: SettingsView,
  },
  {
    path: "/whats-new",
    name: "whats-new",
    component: WhatsNewView,
  },
  {
    path: "/:pathMatch(.*)*",
    redirect: "/",
  },
];

// We use HashHistory here for PyWebView local file loading compatibility
const router = createRouter({
  history: createWebHashHistory(),
  routes,
});

// Leaving a view unmounts its open editors; ask first when one has unsaved
// changes (a toast button or an extension request can navigate any time).
router.beforeEach(async (to, from) => to.path === from.path || (await confirmLeave()));

export default router;
