const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const create=vm.runInNewContext(fs.readFileSync('package/daily_tasks/routine_runtime.js','utf8')+';createRoutineRuntime');

test('five prison claims only passed stages even when future reward icons are visible',async()=>{
  const prison={passId:9,recRewardId:0,battleCnt:0};
  const ids=[9,7,3], claimed=[];
  const roleHelper={getFiveDungeonChallengeTimes:()=>2,getFiveDungeonStageIndex:id=>ids.indexOf(id)};
  const g={ROLE:{stage:{fivePrison:prison}},System:{import:async()=>({roleHelper,StagePointCfg:{getById:()=>({skipAtk:1})}})}};
  g.ROLE.hero={attribute:{attributes:new Map([[1,10]])}};
  const items=ids.map(stageId=>({stageId,node_reward:{stageId,activeInHierarchy:true},btn_skip:{active:stageId===7}}));
  const screen={view:{},curLevelStageList:ids.map(id=>({id})),maxCanChallengeStageId:9};
  const start={clickCallback(){}},skip={clickCallback(){}};
  const h={
    configuration:()=>({cfg:{},defs:{BattleService:{}}}),
    open:()=>screen,uiClass:()=>null,listNode:(_,i)=>({getComponent:()=>items[i]}),
    ui:()=>({findOpen:()=>({view:{button_start:start,btn_Skip:skip}})}),
    wait:fn=>{const value=fn();assert.ok(value);return value;},
    click:button=>{
      if(button===skip){
        prison.passId=7;prison.battleCnt=2;items[1].btn_skip.active=false;
      }else if(button.stageId){
        claimed.push(button.stageId);prison.recRewardId=button.stageId;
      }
    },
    observe:async(_,click,confirmed)=>{await click();assert.ok(confirmed());return {};},
    dismissRewards(){},log(){}
  };
  const result=await create(g,h).dispatch('five_prison_run',{});
  assert.equal(result.left,0);
  assert.deepEqual(claimed,[9,7]);
});
