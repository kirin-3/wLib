<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The girl of wlib.app, in the free space under the sidebar entries. She takes no space from them and gets smaller in
     a short window. When even that does not fit, her picture wraps into a second column, outside the box, so she is not
     there at all. -->
<template>
  <div class="sidebar-girl" aria-hidden="true">
    <div class="sidebar-girl-first"></div>
    <div class="sidebar-girl-picture"></div>
  </div>
</template>

<style scoped>
.sidebar-girl {
  display: flex;
  /* Next to the group gap (flex-grow 1000), so that gap gets the free height first. */
  flex: 1 1 0;
  flex-flow: column wrap;
  align-content: flex-start;
  justify-content: flex-end;
  /* The width of the open sidebar, and no gap above. */
  width: 16rem;
  min-height: 0;
  margin-top: -0.25rem;
  overflow: hidden;
  pointer-events: none;
}
.sidebar-girl-first { flex: 0 0 1px; width: 100%; }
.sidebar-girl-picture {
  /* From 8rem, which fits the window at its first size (1200 x 800), up to 12.75rem. The picture scales with it. */
  flex: 1 0 8rem;
  max-height: 12.75rem;
  width: 100%;
  background: url("../assets/girl.webp") 64% 0 / auto 121.5% no-repeat;
}
</style>
