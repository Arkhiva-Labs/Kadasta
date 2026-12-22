export const CHROME_SHELL_CSS = `
:root[kadasta-shell] {
  --kd-surface: #303030; --kd-field: #292929; --kd-card: #343434;
  --kd-text: #ededeb; --kd-muted: #a6aaa7; --kd-accent: #78b8a8;
  --kd-border: #494d4a; --kd-focus: #9bd3c3;
  --toolbar-bgcolor: var(--kd-surface); --toolbar-color: var(--kd-text);
  --lwt-accent-color: var(--kd-surface); --lwt-text-color: var(--kd-text);
  --lwt-selected-tab-background-color: #464846; --lwt-selected-tab-text-color: var(--kd-text);
  --toolbar-field-background-color: var(--kd-field); --toolbar-field-color: var(--kd-text);
  --toolbar-field-focus-background-color: #292d2b; --toolbar-field-focus-color: var(--kd-text);
  --toolbar-field-border-color: transparent; --toolbar-field-focus-border-color: var(--kd-accent);
  --tab-selected-bgcolor: #464846; --tab-selected-textcolor: var(--kd-text);
  color-scheme: dark;
}
:root[kadasta-shell] #navigator-toolbox { background: var(--kd-surface); border-bottom: 0; }
:root[kadasta-shell] #TabsToolbar { background: var(--kd-surface); min-height: 42px; padding-inline-start: 5px; }
:root[kadasta-shell] #nav-bar { background: var(--kd-surface); border: 0; box-shadow: none; padding: 0 8px 5px; min-height: 42px; }
:root[kadasta-shell] #nav-bar toolbarspring, :root[kadasta-shell] #firefox-view-button { display: none; }
:root[kadasta-shell] #urlbar-container { padding-block: 2px; margin-inline: 3px; }
:root[kadasta-shell] #urlbar-background { border-radius: 22px; background: var(--kd-field); border: 1px solid transparent; box-shadow: none; }
:root[kadasta-shell] #urlbar[focused] #urlbar-background { border-color: var(--kd-accent); }
:root[kadasta-shell] #urlbar-input { font-size: 13px; }
:root[kadasta-shell] .tab-background { border-radius: 18px; margin-block: 5px; border: 0; box-shadow: none !important; }
:root[kadasta-shell] .tabbrowser-tab:is([selected],[visuallyselected]) .tab-background { background: #464846; }
:root[kadasta-shell] .tabbrowser-tab:not([selected]):not([visuallyselected]):hover .tab-background { background: #393c39; }
:root[kadasta-shell] .tabbrowser-tab { min-height: 40px; }
:root[kadasta-shell] .tab-label { font-size: 12px; }
:root[kadasta-shell] #tabbrowser-tabbox { border: 1px solid #414441; border-radius: 5px; overflow: clip; margin: 0 4px 4px; }
:root[kadasta-shell] .titlebar-button { color: #ddd; }
:root[kadasta-shell] #kadasta-room-overview-button {
  appearance: none; width: 32px; height: 32px; min-height: 32px; padding: 0;
  margin: 5px 12px; border-radius: 50%; border: 0; -moz-window-dragging: no-drag;
  background: #3d403d url('data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="%23c0c8c2"%3E%3Crect x="3" y="3" width="6" height="6" rx="1"/%3E%3Crect x="11" y="3" width="6" height="6" rx="1"/%3E%3Crect x="3" y="11" width="6" height="6" rx="1"/%3E%3Crect x="11" y="11" width="6" height="6" rx="1"/%3E%3C/svg%3E') center / 18px 18px no-repeat;
  -moz-user-focus: normal;
}
:root[kadasta-shell] #kadasta-room-overview-button:focus-visible { outline: 2px solid var(--kd-focus); outline-offset: 1px; }
:root[kadasta-shell] #kadasta-room-overview-button:hover { background-color: #505650; }
:root[kadasta-shell] #kadasta-room-overview-button[checked=true] { background-color: #426257; }
:root[kadasta-shell] #kadasta-room-overview-button > :is(.toolbarbutton-icon,.toolbarbutton-text) { display: none; }
:root[kadasta-shell] #kadasta-rooms { display: none; }
:root[kadasta-overview-open] #kadasta-rooms {
  display: flex; position: absolute; left: 50%; top: 6px; transform: translateX(-50%);
  max-width: 260px; z-index: 10; -moz-window-dragging: no-drag; color: #c1c6c1;
}
:root[kadasta-overview-open] #TabsToolbar .toolbar-items { visibility: hidden; }
:root[kadasta-overview-open] #nav-bar, :root[kadasta-overview-open] #PersonalToolbar { visibility: collapse; }
:root[kadasta-overview-open] #tabbrowser-tabbox { border-color: transparent; }
#kadasta-overview[hidden] { display: none !important; }
#kadasta-overview {
  position: fixed; inset: 42px 0 0; z-index: 100000; overflow: auto; box-sizing: border-box;
  background: radial-gradient(ellipse at 50% 54%, #303330 0, #303030 62%);
  color: var(--kd-text); font: 12px "Segoe UI", sans-serif; padding: 36px 2.8vw 52px;
}
#kadasta-overview * { box-sizing: border-box; }
#kadasta-overview-grid { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 34px 2.1vw; align-items: start; }
.kd-room-card { min-width: 0; }
.kd-room-preview, #kadasta-overview-new {
  width: 100%; aspect-ratio: 16/9; display: flex; flex-direction: column; overflow: hidden;
  border: 1px solid #464a46; border-radius: 14px; padding: 3px; background: #333533;
  color: #d9ded9; cursor: pointer; text-align: start; font: inherit;
}
.kd-room-preview[aria-current=true] { outline: 3px solid #719b8d; outline-offset: 1px; }
.kd-room-preview:hover { border-color: #87988d; }
.kd-room-preview:focus-visible, #kadasta-overview-new:focus-visible, #kadasta-overview-close:focus-visible {
  outline: 3px solid var(--kd-focus); outline-offset: 4px;
}
.kd-preview-chrome { flex: 0 0 auto; background: #303030; border-radius: 10px 10px 0 0; font-size: clamp(5px,.31vw,7px); color: #cdd2ce; padding: 3px 6px; }
.kd-preview-tabs { display: flex; gap: 7px; height: 2.6em; align-items: center; }
.kd-preview-tab { background: #454845; padding: 3px 8px; border-radius: 12px; max-width: 42%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kd-preview-address { background: #282b28; border-radius: 12px; padding: 3px 10px; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kd-preview-page { position: relative; flex: 1; min-height: 0; background: #292c29; display: grid; place-items: center; overflow: hidden; border-radius: 0 0 9px 9px; }
.kd-preview-page canvas { width: 100%; height: 100%; object-fit: cover; }
.kd-preview-placeholder { text-align: center; color: #aab4ad; padding: 20px; overflow-wrap: anywhere; }
.kd-preview-placeholder strong { display: block; font-size: clamp(16px,2vw,30px); color: #d0dbd2; font-weight: 450; margin-bottom: 12px; }
.kd-room-caption { display: flex; justify-content: space-between; gap: 10px; padding: 10px 12px 0; min-height: 26px; }
.kd-room-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kd-room-count { color: #929c94; white-space: nowrap; }
#kadasta-overview-new { align-items: center; justify-content: center; padding: 0; color: #737d75; }
#kadasta-overview-new:hover { border-color: #88aa98; color: #a1c5b3; background: #353b35; }
#kadasta-overview-new span { font-size: clamp(42px,4.5vw,68px); line-height: 1; font-weight: 250; }
#kadasta-overview-new-form { width: 100%; aspect-ratio: 16/9; display: flex; flex-direction: column; justify-content: center; gap: 12px; padding: clamp(20px,3vw,50px); border: 1px solid #607f70; border-radius: 14px; background: #303831; }
#kadasta-overview-new-form h2 { font-size: 22px; font-weight: 450; margin: 0 0 8px; }
#kadasta-overview-new-form label { color: #c1cec5; }
#kadasta-room-name { width: 100%; padding: 12px 14px; border: 1px solid #657c6d; border-radius: 8px; background: #272e29; color: #edf3ef; font: 14px "Segoe UI",sans-serif; }
#kadasta-room-name:focus-visible { outline: 2px solid var(--kd-focus); outline-offset: 2px; }
#kadasta-room-create-error { min-height: 16px; margin: 0; color: #f5c4b9; }
.kd-room-create-actions { display: flex; justify-content: end; gap: 9px; }
.kd-room-create-actions button { padding: 9px 14px; border: 1px solid #657c6d; border-radius: 7px; background: #35483c; color: #e7efe9; cursor: pointer; font: inherit; }
#kadasta-room-create-submit { background: #81b49c; color: #15281e; border-color: #8bc4a9; }
.kd-room-create-actions button:focus-visible { outline: 2px solid var(--kd-focus); outline-offset: 2px; }
#kadasta-overview-close { position: fixed; top: 8px; left: 14px; z-index: 100010; border: 0; border-radius: 7px; background: transparent; color: #b7c8bd; font: 12px "Segoe UI",sans-serif; padding: 6px 9px; cursor: pointer; -moz-window-dragging: no-drag; }
#kadasta-overview-close:hover { background: #3b433d; color: #e0eee4; }
@media (max-width: 760px) {
  #kadasta-overview { padding: 25px 20px 40px; }
  #kadasta-overview-grid { grid-template-columns: minmax(0,1fr); gap: 24px; }
}
@media (prefers-reduced-motion: no-preference) { .kd-room-preview, #kadasta-overview-new { transition: border-color 120ms ease, background-color 120ms ease; } }
`;
