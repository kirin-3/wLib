// SPDX-License-Identifier: GPL-3.0-or-later
import { confirmLeave } from "../utils/leaveGuard";
import { createRouter, createWebHashHistory } from "vue-router";
import type { RouteRecordRaw } from "vue-router";
import { askStatsAhead } from "../composables/useStatsAhead";
import { statsAllowed } from "../composables/useStatsEnabled";
import LibraryView from "../views/LibraryView.vue";

// Keep the launch route eager. Load each other page on its first visit.
const DiscoverView = () => import("../views/DiscoverView.vue");
const SettingsView = () => import("../views/SettingsView.vue");
const ExtensionView = () => import("../views/ExtensionView.vue");
const UpdatesView = () => import("../views/UpdatesView.vue");
const DownloadsView = () => import("../views/DownloadsView.vue");
const StatsView = () => import("../views/StatsView.vue");
const StorageView = () => import("../views/StorageView.vue");
const LibraryBackupView = () => import("../views/LibraryBackupView.vue");
const SyncView = () => import("../views/SyncView.vue");
const DiagnosticsView = () => import("../views/DiagnosticsView.vue");
const WhatsNewView = () => import("../views/WhatsNewView.vue");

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
    path: "/stats",
    name: "stats",
    component: StatsView,
    // Also for a page that comes back from the tray.
    beforeEnter: async () => {
      if (!(await statsAllowed())) return "/";
      askStatsAhead();
      return true;
    },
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
