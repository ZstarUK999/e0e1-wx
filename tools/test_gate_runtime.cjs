// 离线验证原生施放、满手腾位、轮放与鬼门关收尾。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let time=1000;
const code=['pve_strategy','pve_ui','gate_runtime'].map(n=>fs.readFileSync('package/plugin_manager/'+n+'.js','utf8')).join('\n');
const make=vm.runInNewContext(code+';createGateRuntime',{Date:{now:()=>time},console});
for(const type of [6,27,10,1]){
  const actions=[], logic={cardCountForLimit:4,cardMaxCount:5,curCardCountDown:4,
    specialCardList:[{cardId:111100},{cardId:111500}],cardScore:new Map(),
    getModifiedSpecialCardCost:()=>new Map(),canUseSpecialCard:()=>true};
  const world={options:{battleData:{type}},battleTime:{battleTime:0},getHeroByHeroIndex:()=>({}),getLayerRoot:()=>({})};
  const b={world,heroIndex:0,logic};
  const node=()=>({emit(){assert.fail('不应模拟触摸')}});
  world.battleSignal={
    useSkill:{emit(hi,skill,start,end,manual,id,uid){
      assert.equal(end.x,990);
      actions.push(id);
      api.confirm(b,id,uid);
    }},
    playerAutoUseCard:{dispatch(){}},
    cutBossLine:{dispatch:()=>actions.push('cut')}
  };
  const comp={cardLogic:logic,inNormalCard:false,cardList:[],specialCardList:logic.specialCardList.map(({cardId})=>
    ({cardId,node:node(cardId),cd:0,blockTime:0,isEnough:true}))};
  const line={world,bossEntity:{},isShowLine:false,node_guide:{worldPosition:{x:700,y:200}},node:{emit:t=>actions.push(t)}};
  const page={battleWorld:world,view:{cardComp:comp},battleWorldView:{bossLineCut:line}};
  const pages={battle:{showing:true,ui:page},guide:{showing:true,cfg:{id:'GuideUI'}}};
  const cc={Vec2:class{constructor(x,y){this.x=x;this.y=y}},Vec3:class{},EventTouch:class{},
    Node:{EventType:{TOUCH_START:'start',TOUCH_MOVE:'move',TOUCH_END:'end',TOUCH_CANCEL:'cancel'}}};
  const modules={consts:{BattleConst:{HERO_INIT_POS:{clone:()=>({})}}},vector:{Vector2:cc.Vec2},helper:{getMergeTargetId:()=>222,getBattleDefaultMonsterPos:()=>1035,getEvolutionSkillId:id=>id,battleSkillViewIndicatorFixBattlePos:p=>p},
    types:{CardItemState:{Common:1}},cfg:{SkillBookCfg:{getById:id=>({type:id===123?1:2,quality:1})},SkillCfg:{getById:()=>({})}}};
  const api=make({UIManager:{ins:{viewParams:pages}}},modules,cc);
  const tick=()=>{world.battleTime.battleTime++;time+=200;api.tick(b)};
  tick();
  if(![6,27].includes(type)){assert.deepEqual(actions,[]);continue;}
  tick();
  assert.deepEqual(actions,[111500,111100]);
  pages.dialog={showing:true};tick();delete pages.dialog;
  world.options.isReplay=true;tick();world.options.isReplay=false;
  logic.checkSpecialCardUseMax=()=>true;tick();logic.checkSpecialCardUseMax=()=>false;
  comp.specialCardList[0].isDragging=true;tick();comp.specialCardList[0].isDragging=false;
  assert.equal(actions.length,2);
  logic.cardList=[{cardId:123,uid:1}];
  comp.cardList=[{skillId:123,node:node(123),cardData:{cardState:1,cardId:123,uid:1}}];
  comp.cardTypeChangeButton={node:node()};
  logic.cardCountForLimit=5;
  tick();
  assert.deepEqual(actions,[111500,111100,123]);
  if(type===6){
    line.isShowLine=true;tick();tick();
    assert.deepEqual(actions.slice(3),['cut']);
  }
}
console.log('通过：鬼门关、深渊、满手腾位、轮放、遮挡、回放、划线与范围限制');
