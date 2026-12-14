// ==UserScript==
// @name 升级弹窗按钮探测
// @description 只读：列出当前 HeroLevelUp 弹窗内的按钮、clickEvents 与 popLevel 标记，用于确认体力扫荡时的正常关闭控件。
// ==/UserScript==
(async function probeHeroLevelUp() {
  const g = globalThis;
  const cc = await g.System.import('cc');
  const cfg = g.CommonUICfgId || (await g.System.import('chunks:///_virtual/ui-common-cfg.ts')).CommonUICfgId;
  const {UIHelper} = await g.System.import('chunks:///_virtual/ui-helper.ts');
  const ui = g.UIManager.ins;
  const helper = ui.root && ui.root.getComponent(UIHelper);
  const retained = ui.find(cfg.HeroLevelUp), screen = ui.findOpen(cfg.HeroLevelUp);
  const path = node => { const parts = []; for (let n = node; n && n !== screen.node.parent; n = n.parent) parts.unshift(n.name); return parts.join('/'); };
  const result = {popLevel: helper ? helper.popLevel : null, level: g.ROLE.level, energy: g.ROLE.energy.energyValue,
    found: !!retained, open: !!screen, state: screen ? screen.state : null, viewKeys: screen && screen.view ? Object.keys(screen.view) : []};
  if (screen) {
    result.buttons = screen.node.getComponentsInChildren(cc.Button).map(b => ({path: path(b.node), active: b.node.activeInHierarchy,
      interactable: b.interactable, closeCallback: b.clickCallback === screen.close,
      events: (b.clickEvents || []).map(e => ({handler: e.handler, component: e._componentName || e.component}))}));
    result.touchNodes = [];
    screen.node.walk(n => { const listeners = n._eventProcessor && n._eventProcessor.touchListener; if (listeners) result.touchNodes.push(path(n)); });
  }
  console.log('[probe.heroLevelUp]', JSON.stringify(result, null, 2));
  return result;
})();
