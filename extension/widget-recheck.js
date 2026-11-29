// SPDX-License-Identifier: GPL-3.0-or-later
(() => {
    function armReturnCheck(check) {
        let armed = true;
        let checking = false;

        function disarm() {
            if (!armed) return;
            armed = false;
            window.removeEventListener('focus', onReturn);
            document.removeEventListener('visibilitychange', onVisibilityChange);
        }

        async function onReturn() {
            if (!armed || checking) return;
            checking = true;
            try {
                if (await check()) disarm();
            } catch (_error) {
                // A failed check can be retried on the next return.
            } finally {
                checking = false;
            }
        }

        function onVisibilityChange() {
            if (document.visibilityState === 'visible') return onReturn();
        }

        window.addEventListener('focus', onReturn);
        document.addEventListener('visibilitychange', onVisibilityChange);
        return disarm;
    }

    globalThis.WLibWidgetRecheck = {armReturnCheck};
})();
