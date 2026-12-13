const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function install(context, name) {
  const source = fs.readFileSync(path.join(__dirname, 'js', name), 'utf8');
  return vm.runInNewContext(`(async()=>{${source}\n})()`, context);
}

test('treasure overlay uses the native map lookup and engine classes', async () => {
  class Label {}
  class Node {
    constructor(name) { this.name = name; this.children = []; this.components = []; this.isValid = true; }
    addChild(child) { this.children.push(child); }
    addComponent(Component) { const comp = new Component(); this.components.push(comp); return comp; }
    getComponent(Component) { return this.components.find(comp => comp instanceof Component); }
    destroy() { this.isValid = false; }
  }
  const room = new Node('room');
  room.components.push({roomType: 5, _visualState: 'EXPLOREABLE'});
  const root = new Node('map');
  root.addChild(room);
  const map = {view: {node_room_root: root}};
  let open = false, tick;
  const cfg = {id: 'TreasureActionMapUI'};
  const game = {
    CommonUICfgId: {TreasureActionMapUI: cfg},
    UIManager: {ins: {findOpen: key => open && key === cfg ? map : null}},
    System: {import: async name => { assert.equal(name, 'cc'); return {Node, Label}; }},
    setInterval(fn) { tick = fn; return 1; },
    clearInterval() { tick = null; },
  };
  const context = {...game, console: {log() {}}};
  await install(context, 'treasure_map_overlay.js');
  assert.equal(context.treasureMapOverlayStatus().mapOpen, false);
  open = true;
  tick();
  const status = context.treasureMapOverlayStatus();
  assert.equal(status.mapOpen, true);
  assert.equal(status.cells, 1);
  assert.equal(status.labels, 1);
  assert.equal(room.children[0].getComponent(Label).string, '小宝箱·可探索');
  assert.equal(room.children[0].getComponent(Label).overflow, 0);
  context.treasureMapOverlayOff();
  assert.equal(context.treasureMapOverlayStatus().labels, 0);
  assert.equal(tick, null);
});

test('treasure export waits for map layers', async () => {
  const context = {UIManager: {}, TREASURE: {room: {layers: new Map()}}, console: {log() {}}};
  await install(context, 'treasure_map_dump.js');
  assert.equal(context.dumpTreasureMap(), null);
  context.TREASURE.room.layers.set(1, {rows: 1, cols: 1, cells: new Map([[1, {status: 0, cellType: 5}]])});
  assert.equal(context.dumpTreasureMap().layers[0].cells[0].cellTypeName, 'BOXROOM');
});
