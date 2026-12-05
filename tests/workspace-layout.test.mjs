import test from 'node:test';
import assert from 'node:assert/strict';
import {layoutEntities, graphEdges, fitViewport, NODE_WIDTH, NODE_HEIGHT} from '../frontend/workspace-layout.js';

test('agent delegation hierarchy and independent roots have stable distinct positions', () => {
  const agents=[{id:'root'},{id:'child',parent_id:'root'},{id:'other'}];
  const layout=layoutEntities(agents);
  assert.ok(layout.get('child').x > layout.get('root').x);
  assert.notDeepEqual(layout.get('root'),layout.get('other'));
  assert.deepEqual([...layout], [...layoutEntities(agents)]);
  assert.deepEqual(graphEdges(agents,'agents'),[{from:'root',to:'child',kind:'delegation'}]);
});

test('task layout honors fan-in dependencies and keeps delegation separate', () => {
  const tasks=[{id:'a'},{id:'b'},{id:'c',depends_on:['a','b']},{id:'d',parent_id:'a',depends_on:['missing']}];
  const layout=layoutEntities(tasks,'tasks');
  assert.ok(layout.get('c').x > Math.max(layout.get('a').x,layout.get('b').x));
  assert.deepEqual(graphEdges(tasks,'tasks'),[{from:'a',to:'c',kind:'dependency'},{from:'b',to:'c',kind:'dependency'},{from:'a',to:'d',kind:'delegation'}]);
});

test('malformed cyclic data remains bounded and renderable', () => {
  const layout=layoutEntities([{id:'a',depends_on:['b']},{id:'b',depends_on:['a']}],'tasks');
  for(const p of layout.values()) assert.ok(Number.isFinite(p.x)&&Number.isFinite(p.y));
});

test('fit places every node within a reasonably sized viewport including negative positions', () => {
  const positions=new Map([['a',{x:-150,y:-80}],['b',{x:750,y:420}]]);
  const v=fitViewport(positions,1000,650);
  for(const p of positions.values()){
    assert.ok(p.x*v.scale+v.x>=0);
    assert.ok(p.y*v.scale+v.y>=0);
    assert.ok((p.x+NODE_WIDTH)*v.scale+v.x<=1000);
    assert.ok((p.y+NODE_HEIGHT)*v.scale+v.y<=650);
  }
  assert.deepEqual(fitViewport(new Map(),0,0),{x:40,y:40,scale:1});
});
