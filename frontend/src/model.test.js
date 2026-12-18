import test from 'node:test';
import assert from 'node:assert/strict';
import {projection,corridorSamples,float,time} from './model.js';
test('projection stays north-up and in bounds',()=>{
 const p=projection([[-88,40],[-85,43]]);
 const [x,y]=p([-88,40]),[x2,y2]=p([-85,43]);
 assert(x<x2 && y>y2 && x>=60 && x2<=740 && y<=395 && y2>=55);
});
test('heatmap ignores unknown hours and deduplicates by worst cell',()=>{
 const route=(lon,forecast)=>({checkpoints:[{lon,lat:40,forecast}]});
 const routes=[route(-88,[2,null]),route(-88.00001,[4,null]),route(-87,[null,1])];
 assert.deepEqual(corridorSamples(routes,0).map(x=>x.risk),[4]);
 assert.deepEqual(corridorSamples(routes,1).map(x=>x.risk),[1]);
});
test('unknown weather and timestamp do not display zero',()=>{
 assert.equal(float(null),'—');assert.equal(float(0),'0.0');assert.equal(time('bad'),'—');
});
