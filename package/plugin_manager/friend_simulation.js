function createFriendSimulation(g) {
  const load = name => g.System.import('chunks:///_virtual/' + name + '.ts');
  let job = null;
  const active = () => job && !job.done;
  const owner = () => String(g.ROLE?.id || '');
  const battleVersion = () => String(g.env?.BATTLE_VERSION || '');
  function cardLogic(world, cards) {
    const system = world.systemManager?.getSystem(cards.SystemMineSpecialCardLogic);
    return system?.cardLogics?.[0] ?? system;
  }
  function finish(run, message, data = {}) {
    if (run.done) return;
    run.done = true;
    run.message = message;
    Object.assign(run, data);
    if (run.restore) run.restore();
    delete run.restore;
  }

  // timeTick is dispatched by the self world before its current frame's hits.
  // The opponent has already finished its last tick when we sample the score.
  function traceScores(battle, rows) {
    const original = battle.updateScore;
    const own = Object.getOwnPropertyDescriptor(battle, 'updateScore');
    function sample(...args) {
      const value = original.apply(this, args);
      const self = this.selfBattleWorld?.battleTime?.battleTick;
      const other = this.otherBattleWorld?.battleTime?.battleTick;
      rows.push([this.curFightTime, this.selfScoreInfo.score, this.otherScoreInfo.score,
        this.selfLastIntervalDmg, this.otherLastIntervalDmg,
        Number.isInteger(self) ? self - 1 : null, Number.isInteger(other) ? other : null]);
      return value;
    }
    battle.updateScore = sample;
    return () => {
      if (battle.updateScore !== sample) return;
      if (own) Object.defineProperty(battle, 'updateScore', own);
      else delete battle.updateScore;
    };
  }

  // Batch timing in milliseconds, summed over rounds. Single watched simulations do not record it.
  function lap(run, key, since) {
    const now = Date.now();
    if (run.timing) run.timing[key] += now - since;
    return now;
  }

  function roundSeed(first, index) {
    const value = first + index * 104729;
    if (!Number.isSafeInteger(value) || value < 0) throw Error('随机种子超出可用范围');
    return value;
  }

  // The game picks each sealed book from the battle id and role id, and every real match has
  // its own id. Reusing the snapshot id would seal the same books in every simulated fight.
  function seedBattle(data, seed) {
    data.randomSeed = seed;
    data.id = seed;
  }

  // Base skins need up to 5 seconds (skin 4) before the entry event fires.
  const ENTRY_LIMIT_MS = 10000;

  // Wait for the real entry events. Forcing baseShowComplete before the
  // entrance systems finish shifts skill timers and changes later random draws.
  function advanceWorlds(battle, manager, worlds, lag, limit) {
    const [self, other] = worlds;
    manager.detachBattleWorlds(worlds);
    for (const world of worlds) battle.configureSkipLogicClock(world);
    const step = self.timeManager.tickInterval * 1000;
    if (!(step > 0 && Number.isFinite(step)) || other.timeManager.tickInterval * 1000 !== step ||
        !(limit > 0 && Number.isFinite(limit))) throw Error('战斗时钟配置无效');
    let time = manager.timestamp;
    for (let i = 0; i < Math.ceil(ENTRY_LIMIT_MS / step) && !battle._battleStartTriggered; i++) {
      time += step;
      self.update(time);
      other.update(time);
    }
    if (!battle._battleStartTriggered) throw Error('双方未完成入场，模拟中止');

    // Ordinary comparisons use a shared clock. Only the original replay can
    // request a measured frame offset. Each world still advances one tick at a time.
    let opponentTick = 0;
    const maxTicks = Math.ceil((limit + 5) * 1000 / step);
    for (let tick = 1; tick <= maxTicks && battle.fightIng; tick++) {
      if (self.isQuitted || other.isQuitted) throw Error('战斗提前退出');
      while (opponentTick < tick - 1 - lag) other.update(time + ++opponentTick * step);
      self.update(time + tick * step);
    }
  }

  // One native deployment. Keep the original request and result callbacks intact.
  function capture(friend, run, defs, cards, cfg) {
    const controller = friend.competitionBattle;
    const start = controller.start;
    const ownStart = Object.getOwnPropertyDescriptor(controller, 'start');
    const timer = setTimeout(() => finish(run, '布阵超时，请重新发起'), 180000);
    function restore() {
      clearTimeout(timer);
      if (controller.start === onStart) {
        if (ownStart) Object.defineProperty(controller, 'start', ownStart);
        else delete controller.start;
      }
      delete run.restore;
    }
    run.restore = restore;
    async function onStart(options) {
      restore();
      if (owner() !== run.role || options.battleType !== defs.EBattleType.goodFriend ||
          String(options.otherId) !== run.target) {
        finish(run, '切磋对象发生变化，未保存');
        return start.apply(this, arguments);
      }
      let snapshot;
      try {
        const source = options.battleData;
        const initial = source.toJSON();
        // Live duelStart payloads need not carry the historical replay version.
        // Store the runtime version separately and leave the native version intact.
        const copyTeam = (team, serialized, expected, side) => {
          if (!team?.team?.size || !serialized?.team || !Object.keys(serialized.team).length)
            throw Error(side + '阵容为空，无法复制开局');
          const id = team.roleId || expected;
          if (String(id) !== expected)
            throw Error(side + '角色不匹配（队伍 ' + id + '，预期 ' + expected + '）');
          return {...serialized, roleId:Number(id)};
        };
        snapshot = JSON.stringify({...initial, type:options.battleType,
          leftTeam:copyTeam(source.leftTeam, initial.leftTeam, run.role, '我方'),
          rightTeam:copyTeam(source.rightTeam, initial.rightTeam, run.target, '对方'),
          training:training(cfg), capturedBattleVersion:battleVersion()});
        restoreData(snapshot, defs, run.target);
      } catch (error) {
        finish(run, '无法保存开局数据：' + error);
        return start.apply(this, arguments);
      }
      run.message = '正在进行原始切磋';
      const show = options.afterResultUi;
      const rows = [];
      const stopTrace = traceScores(this, rows);
      const watchdog = setTimeout(stopTrace, 360000);
      const detach = () => { clearTimeout(watchdog); stopTrace(); };
      const original = {...options, afterResultUi: async function(win, ...args) {
        detach();
        if (owner() === run.role) finish(run, '已记录原始切磋，请关闭游戏结算页后模拟', {snapshot, win, rows});
        return show.call(this, win, ...args);
      }};
      try {
        const value = await start.call(this, original);
        const until = Date.now() + 60000;
        const waitForStart = () => {
          if (run.done || job !== run || owner() !== run.role || this._afterResultUi !== original.afterResultUi) return;
          if (this.fightIng && this._battleStartTriggered) {
            // Read both initialized native card lists before fast-forward can destroy the worlds.
            const read = world => {
              const logic = cardLogic(world, cards);
              return bookRows((logic?.specialCardList || []).map(card => card.cardId), cfg);
            };
            try {
              run.books = {left:read(this.selfBattleWorld), right:read(this.otherBattleWorld)};
            } catch (_) {
              // The snapshot still contains the original equipment for older clients.
            }
            this.skipBattle().catch(error => { run.message = '请手动完成切磋：' + error; });
          } else if (Date.now() < until) setTimeout(waitForStart, 100);
        };
        waitForStart();
        return value;
      } catch (error) {
        detach();
        finish(run, '原始切磋启动失败：' + error);
        throw error;
      }
    }
    controller.start = onStart;
  }

  function restoreData(snapshot, defs, target) {
    const {capturedBattleVersion, ...raw} = JSON.parse(snapshot);
    delete raw.training;
    const data = new defs.BattleData();
    data.setValue(raw);
    if (String(data.leftTeam.roleId) !== owner())
      throw Error('我方角色不匹配（快照 ' + data.leftTeam.roleId + '，当前 ' + owner() + '）');
    if (String(data.rightTeam.roleId) !== target)
      throw Error('好友不匹配（快照 ' + data.rightTeam.roleId + '，已选 ' + target + '）');
    if (data.type !== defs.EBattleType.goodFriend)
      throw Error('快照战斗类型为 ' + data.type + '，需要好友切磋');
    const version = capturedBattleVersion ?? data.version;
    if (battleVersion() && version && String(version) !== battleVersion())
      throw Error('战斗版本已变化（快照 ' + version + '，当前 ' + battleVersion() + '），请重新切磋');
    if (!data.leftTeam.team?.size || !data.rightTeam.team?.size)
      throw Error('还原后的阵容为空，请重新切磋');
    return data;
  }

  const snapshotMeta = args => JSON.parse(args.snapshot).training;

  function bookRows(ids, cfg) {
    return Array.from(new Set(Array.from(ids, Number).filter(id => id > 0)), id =>
      ({id, name:cfg.SkillBookCfg.getById(id)?.name || String(id)}));
  }

  function previewBooks(target, cfg) {
    const skill = g.ROLE.skill;
    const equipped = skill?.equipSkillPlan?.get(skill.equipPlanId || 1)?.skill ?? skill?.equipSkill;
    const account = owner() + ':' + Number(g.ROLE.legion?.legionId || 0);
    const entries = g.__e0e1Passive?.replies;
    const cached = entries && Array.from(entries.values()).reverse().find(entry =>
      entry.cmd === 'game_getrolepreviewinfo' && entry.account === account &&
      String(entry.params?.targetId) === target);
    const preview = cached?.data?.preview;
    const other = String(preview?.id) === target ? preview.equipSkill : null;
    const values = map => map?.values ? map.values() : Object.values(map || {});
    return {left:bookRows(values(equipped),cfg), right:bookRows(values(other),cfg)};
  }

  function books(team, helper, cfg) {
    const world = {options:{battleData:{leftTeam:team}}};
    return bookRows(helper.getCanUseSpecialCard(world).keys(), cfg);
  }

  // Only write to a freshly deserialized battle. Never pass ROLE objects to a world.
  const fighter = team => Array.from(team.team.values()).at(-1);
  function mirror(data, defs) {
    const copy = new defs.BattleTeam();
    copy.setValue(data.leftTeam.toJSON());
    data.rightTeam = copy;
    const ext = defs.EBattleExtType;
    for (const [src, dst] of [[ext.attrTemp, ext.attrTempTarget], [ext.leftBookSkill, ext.rightBookSkill]]) {
      if (dst == null) continue;
      if (data.extData.has(src)) data.extData.set(dst, JSON.parse(JSON.stringify(data.extData.get(src))));
      else data.extData.delete(dst);
    }
  }

  function bounded(value, max, min=0) {
    if (!Number.isInteger(value) || value < min || value > max || !Number.isInteger(max))
      throw Error('方案等级或位置超出当前配置，请重新编辑');
    return value;
  }
  const petAt = (f, slot) => slot ? f.linkedPet.get(slot) : f.pet;
  const skinIds = (skin, cfg) => cfg.SkillBookCfg.getById(skin.skill)?.skill || [];
  const skinsFor = (id,cfg) => cfg.PetSkinCfg.list.filter(x=>x.petId.includes(id));
  const entries = map => Array.from(map || []);
  function skillList(pet, rank, cfg) {
    const list = pet.commonSkill.map(id=>[0,id]);
    for (const [stage,id] of entries(pet.samsaraSkillShow))
      if (+stage<=rank) list.push([+stage,id]);
    return list.map(([stage,id])=>{
      const book=cfg.SkillBookCfg.getById(id);
      return {id,stage,max:book?.levelMax || 1,name:book?.name || String(id)};
    });
  }
  function petInfo(f, slot, cfg) {
    const p=petAt(f,slot), pet=cfg.PetCfg.getById(p?.cfgId);
    if (!pet) return null;
    const skills=slot ? f.petLinkedSkill : p.skillLevel;
    const all=skillList(pet,99,cfg);
    const rank=Math.max(0,...all.filter(x=>skills.has(x.id)).map(x=>x.stage));
    const skins={};
    for (const skin of skinsFor(p.cfgId,cfg)) {
      skins[skin.id]=Math.max(0,...skinIds(skin,cfg).map(id=>skills.get(id)||0));
    }
    return {id:p.cfgId,level:p.level,skin:p.skin,rank,skins,
      skills:Object.fromEntries(all.map(x=>[x.id,skills.get(x.id)||0]))};
  }

  // Store only the player's active formation and book levels with the battle.
  // A linked pet is a skill source, not necessarily the same numbered formation slot.
  function training(cfg) {
    const role=g.ROLE, form=role.pet.formation, plan=form.planOnUsed;
    const members=[0,1,2,3].map(slot=>{
      const uid=slot ? form.plan.get(plan)?.get(slot) : role.pet.fightId;
      const p=role.pet.bag.get(uid);
      if (!p) return null;
      const link=entries(form.linkedSkill.get(plan)).find(([,id])=>id===uid);
      return {id:p.cfgId,uid,link:link?.[0]||0,level:p.level,rank:p.mergerCount,
        quality:p.quality,entry:Array.from(p.entry),skin:p.skin,skills:Object.fromEntries(p.skillLevel),
        skins:Object.fromEntries(skinsFor(p.cfgId,cfg).map(x=>[x.id,role.pet.petSkin.get(p.cfgId)?.get(x.id)?.level||0]))};
    });
    const row=cfg.PetEmbattleCfg.getById(plan), level=form.level.get(plan);
    const weights=[10000,...[1,2,3].map(i=>row?.['support'+i+'Skill']?.[level-1]||0)];
    const bookLevels=Object.fromEntries(role.skill.epicSkillLevel);
    const awakening=Object.fromEntries(entries(role.skill.epicAwakening).map(([id,map])=>[id,Object.fromEntries(map)]));
    return {members,weights,bookLevels,awakening};
  }

  function formationMatches(f,meta) {
    if (!meta?.members[0] || meta.members[0].uid!==f.pet.id || meta.members[0].level!==f.pet.level) return false;
    return meta.members.filter(p=>p?.link).length===f.linkedPet.size &&
      meta.members.every(p=>!p?.link || f.linkedPet.get(p.link)?.cfgId===p.id);
  }

  function changeAttr(f,key,delta) {
    if (!delta) return;
    const attrs=f.attribute;
    attrs.set(+key,(attrs.get(+key)||0)+delta);
  }
  function updateTotals(f) {
    for (const i of [1,4]) {
      const a=f.attribute;
      if (a.has(i+1) && a.has(i+2)) a.set(i,Math.floor(a.get(i+1)*(10000+a.get(i+2))/10000));
    }
  }
  function passiveValue(skill, level, index) {
    return skill.spStat?.[level-1]?.[index] ?? (skill.stat[index] || 0) * level;
  }

  function passiveCatalog(cfg) {
    return cfg.PetSkillCfg.list.map(skill => ({
      id:skill.id, name:skill.name, quality:skill.quality, max:skill.levelMax,
      effects:Array.from({length:skill.levelMax}, (_, i) => {
        const id=skill.skillId?.[i];
        let index=0;
        return skill.desc.replace(/%v/g, () => {
          if (id) return String(cfg.SkillCfg.getById(id)?.cd ?? '?');
          const key=skill.attrType[index];
          const value=passiveValue(skill,i+1,index++);
          return cfg.AttrCfg.getById(key)?.parse===cfg.AttrParseType.percent ? value/100+'%' : String(value);
        });
      })
    }));
  }

  // Only BattlePet (the formation eye) has passives. LinkedPet does not.
  // Native createPet resolves skillId[level-1] from passiveSkill at spawn.
  function applyPassives(f, before, changes, cfg) {
    const after=f.pet.passiveSkill.map(pair=>Array.from(pair));
    for (const [key,pair] of Object.entries(changes || {})) {
      const index=bounded(Number(key),after.length-1);
      if (!Array.isArray(pair) || pair.length!==2) throw Error('被动方案格式错误');
      const [id,level]=pair;
      const skill=cfg.PetSkillCfg.getById(id);
      if (!skill || skill.skillId?.length && !skill.skillId[level-1]) throw Error('被动技能或等级不可用');
      after[index]=[id,bounded(level,skill.levelMax,1)];
    }
    if (new Set(after.map(pair=>pair[0])).size!==after.length) throw Error('同一被动不能重复装备');
    const delta=new Map();
    for (const [pairs,sign] of [[before,-1],[after,1]]) {
      for (const [id,level] of pairs) {
        const skill=cfg.PetSkillCfg.getById(id);
        if (!skill) throw Error('缺少被动配置 '+id);
        skill.attrType.forEach((key,i)=>{
          delta.set(key,(delta.get(key)||0)+sign*passiveValue(skill,level,i));
        });
      }
    }
    for (const [key,value] of delta) changeAttr(f,key,value);
    f.pet.passiveSkill=after;
  }

  function petStats(p,slot,weight,cfg) {
    const result=new Map();
    const add=(key,v)=>result.set(+key,(result.get(+key)||0)+v);
    const rows=cfg.PetLevelAttrCfg.list.filter(x=>x.type===1);
    for (const id of p.entry) rows.push(cfg.PetLevelAttrCfg.getById(id));
    for (const x of rows) if (x) add(x.attrType,Math.floor(x.stat*p.level*weight/10000));
    if (!slot) {
      const row=p.quality===8 ? cfg.PetSamsaraCfg.getById(p.rank) : cfg.PetQualityCfg.getById(p.quality);
      for (const [k,v] of entries(row?.attr)) add(k,v);
    }
    return result;
  }

  function bookStats(f,id,lv,nodes,cfg,sign) {
    const book=cfg.SkillBookCfg.getById(id);
    for (const [field,key] of Object.entries({atkAbs:2,atkPct:3,hpAbs:5,hpPct:6,allDmg:104,redDmg:105,
        PVPDmg:117,PVPredDmg:118,fireDmg:201,waterDmg:202,windDmg:203,terraDmg:204}))
      changeAttr(f,key,sign*(book[field]?.[lv-1]||0));
    for (const [nodeId,value] of nodes) {
      if (!value) continue;
      const n=cfg.SkillBookEvolutionCfg.getById(nodeId);
      const skill=cfg.EvolutionSkillCfg.getById(n.evolutionSkillId[value-1]);
      for (const [k,v] of entries(skill?.evolutionAttr)) changeAttr(f,k,sign*v);
    }
  }

  function editFormation(f,slot,edit,meta,cfg) {
    const old=meta.members[slot];
    if (!old) throw Error('方案引用了空阵位');
    const own=edit.uid ? g.ROLE.pet.bag.get(edit.uid) : null;
    const id=edit.id??old.id;
    const pet=cfg.PetCfg.getById(id);
    if (!pet || (edit.uid && own?.cfgId!==id)) throw Error('鬼仆与方案不匹配');
    const rank=bounded(edit.rank??own?.mergerCount??(pet.samsara?old.rank:0),pet.samsara?cfg.PetSamsaraCfg.list.length-1:0);
    const quality=own?.quality??(rank?8:old.quality);
    const level=bounded(edit.level??own?.level??old.level,cfg.PetLevelAttrCfg.list[0].levelMax,1);
    const next={id,level,rank,quality,entry:own?.entry??old.entry};
    for (const [key,v] of petStats(old,slot,meta.weights[slot],cfg)) changeAttr(f,key,-v);
    for (const [key,v] of petStats(next,slot,meta.weights[slot],cfg)) changeAttr(f,key,v);
    if (!slot || old.link) {
      const target=petAt(f,old.link);
      if (old.id===id && !own && rank===old.rank && !edit.skills && !edit.skins) {
        target.level=level;
      } else {
        editPet(f,old.link,{...edit,rank,level},cfg);
      }
    }
    if (slot && old.id!==id) {
      for (const key of cfg.PetCfg.getById(old.id).embattleSkill) f.pet.skillLevel.delete(key);
      for (const s of skinsFor(old.id,cfg)) for (const key of s.embattleSkillExtra) f.pet.skillLevel.delete(key);
    }
    if (slot && pet.embattleSkill.length) {
      pet.embattleSkill.forEach((key,i)=>{
        const lv=edit.skills?.[pet.commonSkill[i]]??own?.skillLevel.get(pet.commonSkill[i])??old.skills[pet.commonSkill[i]]??1;
        f.pet.skillLevel.set(key,lv);
      });
      for (const s of skinsFor(id,cfg)) for (const key of s.embattleSkillExtra) {
        const lv=edit.skins?.[s.id]??(own?g.ROLE.pet.petSkin.get(id)?.get(s.id)?.level||0:old.id===id?old.skins[s.id]:s.level);
        if (lv) f.pet.skillLevel.set(key,lv);
        else f.pet.skillLevel.delete(key);
      }
    }
  }

  // Passive replies are JSON copies, so map keys are strings here.
  function previewFormation(preview, cfg, at) {
    const form=preview?.formationPetInfo;
    const row=cfg.PetEmbattleCfg.getById(form?.formationId);
    if (!row || !preview.pet?.id || !form.formationLevel) return null;
    const weights=[10000,...[1,2,3].map(i=>row['support'+i+'Skill']?.[form.formationLevel-1])];
    const members=[0,1,2,3].map(slot=>{
      const p=slot ? form.formationPetInfo?.[slot] : preview.pet;
      if (!p?.cfgId) return null;
      const skins=slot ? p.skinLevel : preview.petSkinLevel;
      const link=slot && Object.entries(form.linkedSkill||{}).find(([,uid])=>uid===p.id);
      return {id:p.cfgId,uid:p.id,link:link ? +link[0] : 0,level:p.level,rank:p.mergerCount??0,
        quality:p.quality,entry:p.entry,skin:p.skin||0,skills:p.skillLevel||{},
        skins:Object.fromEntries(skinsFor(p.cfgId,cfg).map(s=>[s.id,skins?.[s.id]?.level||0]))};
    });
    if (!members[0] || members.some((p,i)=>p && (!(weights[i]>0) || !p.level || !p.quality ||
        !Array.isArray(p.entry) || p.entry.some(id=>!cfg.PetLevelAttrCfg.getById(id))))) return null;
    return {target:String(preview.id),at,members,weights,formationLevel:form.formationLevel,
      passives:preview.pet.passiveSkill};
  }

  function passiveFormations(cfg, known, friends) {
    const account=owner()+':'+Number(g.ROLE.legion?.legionId||0);
    const profiles={};
    for (const entry of g.__e0e1Passive?.replies?.values()||[]) {
      if (entry.cmd!=='game_getrolepreviewinfo' || entry.account!==account) continue;
      const id=String(entry.params?.targetId);
      if (!friends.has(id) || id===owner() || entry.at<=(known?.[id]||0)) continue;
      const preview=entry.data?.preview;
      if (String(preview?.id)!==id) continue;
      const profile=previewFormation(preview,cfg,entry.at);
      if (profile) profiles[id]=profile;
    }
    return profiles;
  }

  function friendMeta(team,profile) {
    const f = fighter(team);
    const meta={guest:true, bookLevels:Object.fromEntries(f.equipSkills), awakening:{}};
    if (profile?.target!==String(team.roleId) || !profile?.members?.[0] ||
        !formationMatches(f,profile)) return meta;
    const eye=profile.members[0];
    if (eye.id!==f.pet.cfgId || eye.quality!==f.pet.quality || eye.skin!==(f.pet.skin||0) ||
        profile.members.some(p=>p?.link && f.linkedPet.get(p.link)?.level!==p.level) ||
        JSON.stringify(profile.passives)!==JSON.stringify(f.pet.passiveSkill.map(pair=>Array.from(pair)))) return meta;
    return {...meta,members:profile.members,weights:profile.weights,formationLevel:profile.formationLevel};
  }

  function describe(data, helper, cfg, meta) {
    const f=fighter(data.leftTeam);
    const equipped=team=>books(team,helper,cfg).map(x=>({...x,level:fighter(team).equipSkills.get(x.id)}));
    const owned=new Map();
    for (const p of meta?.guest ? [] : g.ROLE.pet.bag.values()) {
      const old=owned.get(p.cfgId);
      if (!old || old.level<p.level) owned.set(p.cfgId,p);
    }
    const pets=cfg.PetCfg.list.map(p=>{
      const own=owned.get(p.id);
      const skins=skinsFor(p.id,cfg).map(x=>({id:x.id,name:x.name,max:x.level,
        level:meta?.guest ? 0 : g.ROLE.pet.petSkin.get(p.id)?.get(x.id)?.level || 0}));
      return {id:p.id,name:p.name,skins,embattle:!!p.embattleSkill.length,ranked:!!p.samsara,skills:skillList(p,99,cfg),
        own:own ? {uid:own.id,level:own.level,rank:own.mergerCount,skin:own.skin,
          passives:own.passiveSkill.map(pair=>Array.from(pair)),
          skills:Object.fromEntries(own.skillLevel),skins:Object.fromEntries(skins.map(x=>[x.id,x.level]))}:null};
    });
    const complete=!!meta?.members && formationMatches(f,meta);
    const slots=complete?meta.members:[0,1,2,3].map(slot=>petInfo(f,slot,cfg));
    if (slots[0]) slots[0].passives=f.pet.passiveSkill.map(pair=>Array.from(pair));
    return {complete,guest:!!meta?.guest,left:equipped(data.leftTeam),right:equipped(data.rightTeam),
      slots,pets,passives:passiveCatalog(cfg),formationLevel:meta?.formationLevel,weights:meta?.weights,
      eyeGrowth:cfg.PetLevelAttrCfg.list.filter(x=>x.type===1).map(x=>[x.attrType,x.stat]),
      limits:cfg.PetSamsaraCfg.list.map(x=>x.levelLimit),
      catalog:cfg.SkillBookCfg.list.filter(x=>x.type===cfg.SkillBookType.SPECIALCARD).map(x=>({
        id:x.id,name:x.name,max:x.levelMax,level:meta?.bookLevels[x.id]??(meta?.guest ? 1 : g.ROLE.skill.epicSkillLevel.get(x.id)||1),
        nodes:cfg.SkillBookEvolutionCfg.list.filter(n=>n.skillBookBelong===x.id).map(n=>({
          id:n.id,name:n.name,max:n.maxLevel,level:n.bookLevel,parents:n.parentNode,
          value:f.epicAwakening.get(x.id)?.get(n.id)??(meta ? meta.awakening[x.id]?.[n.id]||0 : g.ROLE.skill.epicAwakening.get(x.id)?.get(n.id)||0)
        }))
      }))};
  }

  function editBooks(f, changes, cfg, meta) {
    const original=entries(f.equipSkills);
    const updated=[], seen=new Set();
    let slot=0;
    for (const [old,lv] of original) {
      if (cfg.SkillBookCfg.getById(old)?.type!==cfg.SkillBookType.SPECIALCARD) {
        updated.push([old,lv]); continue;
      }
      const edit=changes[slot++] || {}, id=edit.id??old;
      const book=cfg.SkillBookCfg.getById(id);
      if (book?.type!==cfg.SkillBookType.SPECIALCARD || seen.has(id)) throw Error('天书重复或不可装备');
      seen.add(id);
      const fallback=meta?.guest ? 1 : g.ROLE.skill.epicSkillLevel.get(id)||1;
      const level=bounded(edit.level??(old===id?lv:meta?.bookLevels[id]??fallback),book.levelMax,1);
      updated.push([id,level]);
      f.skillLevel.delete(old);
      const base=meta ? Object.entries(meta.awakening[id]||{}).map(([k,v])=>[+k,v]) : g.ROLE.skill.epicAwakening.get(id);
      const nodes=new Map(f.epicAwakening.get(id) || base || []);
      const priorNodes=new Map(nodes);
      if (id!==old || edit.nodes || level!==lv) {
        if (level<book.levelMax) nodes.clear();
        for (const [key,value] of Object.entries(edit.nodes||{})) {
          const n=cfg.SkillBookEvolutionCfg.getById(+key);
          if (n?.skillBookBelong!==id) throw Error('觉醒节点不匹配');
          if (bounded(value,n.maxLevel)) nodes.set(+key,value);
          else nodes.delete(+key);
        }
        for (const [key,value] of nodes) {
          const n=cfg.SkillBookEvolutionCfg.getById(key);
          if (value && (level<book.levelMax || n.parentNode.some(parent=>!nodes.get(parent))))
            throw Error(book.name+' 觉醒需要满级天书及前置节点');
        }
        f.epicAwakening.set(id,nodes);
        const previous=meta?.bookLevels[id]??(id===old?lv:meta?.guest?0:g.ROLE.skill.epicSkillLevel.get(id)||0);
        bookStats(f,id,previous,priorNodes,cfg,-1);
        bookStats(f,id,level,nodes,cfg,1);
      }
    }
    for (const key of Object.keys(changes)) bounded(+key,slot-1);
    f.equipSkills.clear();
    for (const [id,level] of updated) {
      f.equipSkills.set(id,level);
      if (seen.has(id)) f.skillLevel.set(id,level);
    }
  }

  function editPet(f, slot, edit, cfg) {
    const p=petAt(f,slot), old=petInfo(f,slot,cfg);
    if (!old) throw Error('此阵位未参战，请刷新布阵');
    const id=edit.id??old.id, pet=cfg.PetCfg.getById(id), prior=cfg.PetCfg.getById(old.id);
    const owned=edit.uid ? g.ROLE.pet.bag.get(edit.uid) : null;
    if (!pet || (edit.uid && owned?.cfgId!==id)) throw Error('鬼仆已变化，请重新选择');
    const rank=bounded(edit.rank??owned?.mergerCount??(pet.samsara?old.rank:0),pet.samsara?cfg.PetSamsaraCfg.list.length-1:0);
    const skills=slot ? f.petLinkedSkill : p.skillLevel;
    const before=skillList(prior,99,cfg);
    for (const x of before) skills.delete(x.id);
    for (const [,ids] of entries(prior.samsaraExtraSkill)) for (const key of ids) skills.delete(key);
    for (const skin of skinsFor(old.id,cfg)) {
      for (const key of skinIds(skin,cfg)) skills.delete(key);
      for (const row of [...skin.eyeSkillParam,...skin.footSkillParam])
        for (const [key] of row) {p.skillParam.delete(key);f.pet.skillParam.delete(key);}
    }
    for (const [,param] of entries(prior.samsaraSkillShowParam)) {
      const key=param.split('-')[0];
      p.skillParam.delete(key);f.pet.skillParam.delete(key);
    }
    p.cfgId=id;
    p.level=bounded(edit.level??owned?.level??old.level,cfg.PetLevelAttrCfg.list[0].levelMax,1);
    if (owned) {
      p.quality=owned.quality;
      if (!slot) {
        p.id=owned.id;
        p.passiveSkill=owned.passiveSkill.map(pair=>Array.from(pair));
      }
    } else if (rank) p.quality=8;
    p.skin=edit.skin??owned?.skin??(id===old.id?old.skin:0);
    for (const [index,x] of skillList(pet,rank,cfg).entries()) {
      const priorSkill=x.stage ? before.find(s=>s.stage===x.stage) : prior.commonSkill[index] && before[index];
      const inherited=old.skills[priorSkill?.id]||1;
      skills.set(x.id,bounded(edit.skills?.[x.id]??owned?.skillLevel.get(x.id)??Math.min(inherited,x.max),x.max,1));
    }
    for (const [stage,ids] of entries(pet.samsaraExtraSkill))
      if (+stage<=rank) for (const key of ids) skills.set(key,1);
    const setParam=(key,value)=>{p.skillParam.set(key,value);f.pet.skillParam.set(key,value);};
    for (const [stage,param] of entries(pet.samsaraSkillShowParam)) {
      const [key,value]=param.split('-');
      if (+stage<=rank) setParam(key,+value);
    }
    for (const skin of skinsFor(id,cfg)) {
      const base=owned ? g.ROLE.pet.petSkin.get(id)?.get(skin.id)?.level||0 :
        id===old.id?old.skins[skin.id]:skin.level;
      const level=bounded(edit.skins?.[skin.id]??base,skin.level);
      if (!level) {if (p.skin===skin.id) p.skin=0;continue;}
      const skill=skinIds(skin,cfg)[level-1];
      if (!skill) throw Error('缺少皮肤技能配置');
      skills.set(skill,level);
      for (const [key,value] of (slot?skin.footSkillParam[level-1]:null) || skin.eyeSkillParam[level-1] || [])
        setParam(key,value);
    }
  }

  function prepare(args, defs, cfg) {
    const data=restoreData(args.snapshot,defs,args.target);
    const pair=!!args.leftSnapshot;
    if (pair) {
      if (args.mirror) throw Error('好友对战不能同时启用自身镜像');
      // Restore twice even for the same friend so each side owns its maps and pet state.
      const source=restoreData(args.leftSnapshot,defs,args.leftTarget);
      data.leftTeam=source.rightTeam;
      data.roleId=data.leftTeam.roleId;
      const ext=defs.EBattleExtType;
      for (const [from,to] of [[ext.attrTempTarget,ext.attrTemp],[ext.rightBookSkill,ext.leftBookSkill]]) {
        if (source.extData.has(from)) data.extData.set(to,source.extData.get(from));
        else data.extData.delete(to);
      }
    } else if (args.mirror) mirror(data,defs);
    const trainingData=pair ? null : snapshotMeta(args);
    for (const [team,side] of [[data.leftTeam,args.left],[data.rightTeam,args.mirror||pair?args.right:null]]) {
      if (!side) continue;
      const meta=pair ? friendMeta(team,team===data.leftTeam ? args.leftProfile : args.rightProfile) : trainingData;
      const f=fighter(team);
      const complete=!!meta?.members && formationMatches(f,meta);
      const initial=[2,3,5,6].map(k=>f.attribute.get(k));
      if (side.books && Object.keys(side.books).length) editBooks(f,side.books,cfg,meta);
      for (const [key,edit] of Object.entries(side.pets||{})) {
        const slot=bounded(+key,3);
        if (pair && edit.uid) throw Error('好友模拟不能引用自己的背包，请使用继承方案');
        if (slot && edit.passives) throw Error('阵脚不能设置阵眼被动');
        const before=!slot && f.pet.passiveSkill;
        const onlyPassives=!slot && edit.passives && (edit.id??f.pet.cfgId)===f.pet.cfgId &&
          Object.keys(edit).every(k=>k==='passives'||k==='id');
        if (pair && !complete && edit.level != null) {
          const pet=petAt(f,slot);
          if (!pet) throw Error('此好友阵位未参战');
          const level=bounded(edit.level,cfg.PetLevelAttrCfg.list[0].levelMax,1);
          if (slot && level!==pet.level) throw Error('好友阵脚缺少阵法比例，请移除阵脚等级修改');
          // Preserve the unknown contributions in the snapshot. Only the eye
          // has a known weight (100%), and only type 1 growth is unconditional.
          if (!slot && level!==pet.level) {
            for (const row of cfg.PetLevelAttrCfg.list) {
              if (row.type===1) changeAttr(f,row.attrType,
                Math.floor(row.stat*level)-Math.floor(row.stat*pet.level));
            }
            pet.level=level;
          }
          if ((edit.id??pet.cfgId)===pet.cfgId &&
              Object.keys(edit).every(k=>['id','level','passives'].includes(k))) {
            if (edit.passives) applyPassives(f,before,edit.passives,cfg);
            continue;
          }
        }
        if (!onlyPassives) {
          if (complete) editFormation(f,slot,edit,meta,cfg);
          else editPet(f,slot,edit,cfg);
        }
        if (!slot && (edit.passives || edit.uid)) applyPassives(f,before,edit.passives,cfg);
      }
      const ids=complete ? meta.members.map((p,i)=>side.pets?.[i]?.id??p?.id).filter(Boolean) :
        [f.pet,...f.linkedPet.values()].map(p=>p.cfgId).filter(Boolean);
      if (Object.keys(side.pets||{}).length && new Set(ids).size!==ids.length) throw Error('鬼仆不能重复上阵');
      if ([2,3,5,6].some((k,i)=>f.attribute.get(k)!==initial[i])) updateTotals(f);
    }
    return data;
  }

  // A blood moon set ends once both sides have lost, i.e. when the first winner falls.
  // Healing teams could keep winning at 1 stamina, so a set is also capped.
  const STREAK_LIMIT = 30;

  function streakCosts(streak) {
    if (!Array.isArray(streak?.cost) || streak.cost.length !== 2) throw Error('血月连战缺少耐力消耗设置');
    return streak.cost.map(value => bounded(value, 99));
  }

  // Match recordings show both sides pay stamina after every fight, down to 1. The winner
  // keeps its remaining HP as an absolute value. The loser revives with full HP and stamina.
  function nextFighters(fighters, costs, result) {
    return fighters.map((fighter, index) => result.win === !index ?
      {energy:Math.max(1, fighter.energy - costs[index]), hp:Math.max(1, Math.floor(result.hp[index]))} :
      {energy:100, hp:null});
  }

  function heroLife(world) {
    const life = world?.getFightHero?.()?.compLife;
    const read = value => value == null ? NaN : Number(value.toNumber ? value.toNumber() : value);
    const current = read(life?.current), max = read(life?.max);
    if (!Number.isFinite(current) || !(max > 0)) throw Error('无法读取主角生命值，血月连战不可用');
    return {current:Math.max(0, current), max};
  }

  // Each fight reads stamina from args and inherited HP from the native team option.
  async function streakSet(run, first, args, costs, defs, fight, index) {
    const key = defs.EBattleTeamOpType.seasonHp;
    if (key == null) throw Error('当前版本不支持血月生命继承');
    let fighters = [args.left, args.right].map(side => ({energy:side?.energy ?? 100, hp:null}));
    let firstWin;
    for (let bout = 0; bout < STREAK_LIMIT; bout++) {
      const [left, right] = fighters;
      const round = {...args, left:{...args.left, energy:left.energy}, right:{...args.right, energy:right.energy}};
      const result = await fight(round, roundSeed(first, index * STREAK_LIMIT + bout), data => {
        [data.leftTeam, data.rightTeam].forEach((team, i) => {
          if (fighters[i].hp) team.options.set(key, fighters[i].hp);
          else team.options.delete(key);
        });
      }, fighters);
      if (!result) return;
      Object.assign(result, {set:index, energy:[left.energy, right.energy]});
      run.rounds.push(result);
      firstWin ??= result.win;
      if (result.win !== firstWin) return;
      fighters = nextFighters(fighters, costs, result);
    }
  }

  async function batch(run, defs, helper, cfg, args, ui, manager) {
    run.rounds = [];
    run.timing = {rounds:0, prepare:0, load:0, build:0, ready:0, forward:0, cleanup:0, idle:0, slowest:0};
    let wins = 0;
    const firstSeed = args.seed ?? Math.floor(Math.random() * 2147483646);
    const costs = args.streak ? streakCosts(args.streak) : null;
    let label = '';
    async function fight(options, seed, adjust, fighters) {
      const started = Date.now();
      await new Promise(resolve => setTimeout(resolve, 0));
      const at = lap(run, 'idle', started);
      if (run.done) return;
      if (manager.inBattle() || Date.now() >= run.expires) throw Error('已进入战斗或模拟超时');
      run.message = '正在快速模拟 ' + label + '，已胜 ' + wins + ' 局';
      const data = prepare(options, defs, cfg);
      if (seed != null) seedBattle(data, seed);
      adjust?.(data);
      lap(run, 'prepare', at);
      const result = await simulate(run, data, defs, helper, cfg, options, ui, manager, fighters);
      run.timing.rounds++;
      run.timing.slowest = Math.max(run.timing.slowest, Date.now() - started);
      if (result.win) wins++;
      return result;
    }
    for (let i = 0; i < args.count; i++) {
      label = (i + 1) + '/' + args.count + (costs ? ' 轮' : '');
      if (costs) {
        await streakSet(run, firstSeed, args, costs, defs, fight, i);
      } else {
        const result = await fight(args, args.replaySeed ? null : roundSeed(firstSeed, i));
        if (result) run.rounds.push(result);
      }
      if (run.done) return;
    }
    const total = run.rounds.length;
    finish(run, (costs ? args.count + ' 轮连战共 ' : '') + total + ' 局完成，' + wins + ' 胜 ' + (total - wins) +
      ' 负，胜率 ' + (100 * wins / total).toFixed(1) + '%');
  }

  // Mount only the native world layers. Never enter start(), which clears the
  // lobby, plays music and opens the transition and battle screens.
  async function fastRound(run, battle, data, type, stageId, view, manager, result, fighters) {
    let at = Date.now();
    const root = battle._nodeRoot = await view.viewHelper.createArenaBattleWorld();
    root.active = false;
    function check() {
      if (run.done || owner() !== run.role || Date.now() >= run.expires) throw Error('模拟已中止');
    }
    check();
    if (manager.inBattle()) throw Error('游戏已进入战斗');
    let outcome, life;
    battle.endFight = win => {
      if (!battle.fightIng) return;
      battle.fightIng = false;
      outcome = win;
      if (fighters) life = [battle.selfBattleWorld, battle.otherBattleWorld].map(heroLife);
    };
    battle.mountBattles(data, type, stageId, root.getChildByName('mine_battle_world1'),
      root.getChildByName('mine_battle_world2'));
    const worlds = [battle.selfBattleWorld, battle.otherBattleWorld];
    for (const world of worlds) battle.disableBattleViewSystems(world);
    battle._deferSelf.resolve(true);
    battle._deferOther.resolve(true);
    battle.fightIng = true;
    battle.setTimeScale(1);
    at = lap(run, 'build', at);
    // Let the engine initialize both teams and dispatch Ready on its own frames.
    const until = Date.now() + 15000;
    while (!battle._startStateTriggered) {
      check();
      if (Date.now() >= until || worlds.some(world => world.isQuitted))
        throw Error('战斗初始化超时');
      await new Promise(resolve => setTimeout(resolve, 16));
    }
    check();
    const initial = fighters && worlds.map(heroLife);
    initial?.forEach((state, i) => {
      // Full HP despite a clearly lower inherited value means the client ignored the option.
      if (fighters[i].hp && fighters[i].hp < state.max * 0.98 && state.current >= state.max * 0.999)
        throw Error('游戏未应用继承的生命值，连战结果无效');
    });
    at = lap(run, 'ready', at);
    advanceWorlds(battle, manager, worlds, run.frameLag || 0, run.rules[3]);
    lap(run, 'forward', at);
    if (typeof outcome !== 'boolean') throw Error('快进未产生胜负');
    const summary = result(outcome);
    if (fighters) {
      summary.start = initial.map(state => Math.round(state.current));
      summary.max = initial.map(state => Math.round(state.max));
      summary.hp = life.map(state => Math.round(state.current));
    }
    return summary;
  }

  async function simulate(run, data, defs, helper, cfg, args, ui, manager, fighters) {
    const loading = Date.now();
    const [dual, view, cards, uiModule] = await Promise.all([
      load('dual-score-pvp-battle-manager'), load('view-helper'), load('system-mine-special-card-logic'),
      load('ui-manager')
    ]);
    if (manager) lap(run, 'load', loading);
    const mode=args.mode || 'season';
    if (!['season','goodFriend','arena'].includes(mode)) throw Error('未知对战规则');
    const type = defs.EBattleType[mode];
    const stageId = helper.getPvpCfg(type)?.PVPStageId;
    if (!stageId || !cfg.StagePointCfg.getById(stageId)) throw Error('关卡配置不可用');
    // Match settings apply to both teams even when the opponent's loadout is locked.
    const bans = [args.left || {}, args.right || {}].map(({energy=100, banned=[]}, index) => {
      const team = index ? data.rightTeam : data.leftTeam;
      if (mode==='season' && (!Number.isInteger(energy) || energy < 1 || energy > 100))
        throw Error('血月耐力应为 1～100，请检查方案');
      // Actual membership is checked against each initialized world's specialCardList below.
      if (!Array.isArray(banned) || banned.some(id => !Number.isSafeInteger(id) || !cfg.SkillBookCfg.getById(id)))
        throw Error('天书配置不可用');
      if (mode==='season')
        team.options.set(defs.EBattleTeamOpType.seasonEnergy, energy);
      return banned;
    });
    if (run.done || owner() !== run.role) throw Error('角色已切换');
    const battle = new dual.DualScorePvpBattleManager();
    // The generic season skip expects a server request. This instance only steps local worlds.
    battle.skipBattle = function() {
      if (this.fightIng && this._battleStartTriggered && !this._skipRequesting)
        this.skipBattleLocalFastForward();
    };
    const rows = [];
    if (args.replaySeed) traceScores(battle, rows);
    const pending = bans.map(ids => new Set(ids));
    // wireSealCross calls the receiving world's randomBanOnceSpecialCard.
    // A manual selection replaces that world's random bans for this simulation.
    const overrides = new Map();
    function useManualBans(world, index) {
      if (!world || !bans[index].length) return;
      const logic = cardLogic(world, cards);
      if (typeof logic?.randomBanOnceSpecialCard !== 'function' || overrides.has(logic)) return;
      const key = 'randomBanOnceSpecialCard';
      const original = Object.getOwnPropertyDescriptor(logic, key);
      const skipRandom = () => {};
      logic[key] = skipRandom;
      overrides.set(logic, () => {
        if (logic[key] !== skipRandom) return;
        if (original) Object.defineProperty(logic, key, original);
        else delete logic[key];
      });
    }
    function restoreBans() {
      for (const restore of overrides.values()) restore();
      overrides.clear();
    }
    const mount = battle.mountBattles;
    const battleManager = manager || (await load('battle-manager')).BattleManager.ins;
    battle.mountBattles = function(...params) {
      // World creation is synchronous. Tag only this pair, including the reversed world.
      const marker = {id:run.id, skip:!!manager};
      const previous = battleManager.__e0e1Duel;
      battleManager.__e0e1Duel = marker;
      try {
        const result = mount.apply(this, params);
        [this.selfBattleWorld, this.otherBattleWorld].forEach((world,index)=>{
          if (world) world.__e0e1Duel = marker;
          useManualBans(world,index);
        });
        return result;
      } finally {
        if (previous === undefined) delete battleManager.__e0e1Duel;
        else battleManager.__e0e1Duel = previous;
      }
    };
    const trigger = battle.tryTriggerPvpBattleStart;
    battle.tryTriggerPvpBattleStart = function() {
      // battleStartSignal synchronously creates and shuffles both specialCardLists.
      // Apply once after that transition, before the first auto-use tick.
      const started = this._battleStartTriggered;
      if (!started) [this.selfBattleWorld, this.otherBattleWorld].forEach(useManualBans);
      const result = trigger.apply(this, arguments);
      if (!started && this._battleStartTriggered) {
        [this.selfBattleWorld, this.otherBattleWorld].forEach((world, index) => {
          if (!pending[index].size) return;
          useManualBans(world, index);
          const logic = cardLogic(world, cards);
          if (!Array.isArray(logic?.banCardList)) return;
          for (const id of pending[index]) {
            const card = logic.specialCardList?.find(item => Number(item.cardId) === id);
            if (!card) continue;
            // The native tick checks includes(card.cardId) using strict equality.
            const key = card.cardId;
            const alreadyBanned = logic.banCardList.includes(key);
            if (!alreadyBanned) logic.banCardList.push(key);
            pending[index].delete(id);
            if (!alreadyBanned) world.battleSignal.mineSpecialCardSeal.dispatch(key);
          }
        });
      }
      return result;
    };
    // Season type activates native member scaling, damage multipliers and special crit.
    // No friend module, requestEndBattle or result service on this instance.
    data.type = type;
    data.stageId = stageId;
    const cleanup = () => {
      restoreBans();
      for (const world of [battle.selfBattleWorld, battle.otherBattleWorld]) {
        if (world && !world.isQuitted) world.quitBattle();
      }
      if (battle._nodeRoot?.isValid) battle._nodeRoot.destroy();
    };
    function result(win) {
      const missing = pending.flatMap((ids, index) => Array.from(ids, id =>
        (index ? '对方' : '我方') + '「' + (cfg.SkillBookCfg.getById(id)?.name || id) + '」'));
      if (missing.length) throw Error(missing.join('、') + '未能封禁，本次结果无效');
      return {win, seconds:battle.curFightTime,seed:data.randomSeed,rows:args.replaySeed ? rows : undefined,
        scores:[battle.selfScoreInfo.score, battle.otherScoreInfo.score]};
    }
    if (manager) {
      try {
        return await fastRound(run, battle, data, type, stageId, view, manager, result, fighters);
      } finally {
        const cleaning = Date.now();
        manager.detachBattleWorlds([battle.selfBattleWorld, battle.otherBattleWorld]);
        cleanup();
        lap(run, 'cleanup', cleaning);
      }
    }
    // start() may replace the internal handler, so wrap the stable endFight entry.
    const end = battle.endFight;
    battle.endFight = async function(...params) {
      if (!this.fightIng) return;
      restoreBans();
      try {
        await end.apply(this, params);
      } catch (error) {
        finish(run, '模拟结束异常：' + error);
        cleanup();
      } finally {
        if (owner() === run.role && !ui.findOpen(g.CommonUICfgId.MainUI))
          await ui.openAwaitLoad(g.CommonUICfgId.MainUI);
      }
    };
    try {
      await battle.start({
        battleData:data, battleType:type, stageId, otherId:data.rightTeam.roleId,
        defaultScale:2, enableSkip:true,
        createWorldRoot:() => view.viewHelper.createArenaBattleWorld(),
        finshFunc:async win => {
          try { finish(run, '本地模拟完成', result(win)); }
          catch (error) { return finish(run, error.message); }
          uiModule.TOAST?.(win ? '本地模拟 · 我方胜利' : '本地模拟 · 我方失败');
        }
      });
    } catch (error) {
      cleanup();
      finish(run, '模拟启动失败：' + error);
      if (owner() === run.role) await ui.openAwaitLoad(g.CommonUICfgId.MainUI);
    }
  }

  async function command(args) {
    const role = owner();
    if (!role || role === '0') throw Error('请先进入游戏');
    if (args.op !== 'friends' && args.role !== role) throw Error('角色已切换，请重新打开好友列表');
    if (args.op === 'cancel' && job?.batch && job.id===args.id && job.role===role) {
      finish(job,'已停止，完成 '+job.rounds.length+' 局');
      return {done:true};
    }
    if (args.op === 'status') {
      if (!job || job.id !== args.id || job.role !== role) throw Error('对局已失效，请重新打开好友列表');
      const {restore, ...status} = job;
      if (!job.done) delete status.rounds;
      return status;
    }
    const [{GET_MODULE}, {ModuleLocalType}, defs, {battleHelper}, cfg, {BattleManager}] =
      await Promise.all(['module-manager','base-module','define-index','battle-helper','configs','battle-manager'].map(load));
    const friend = GET_MODULE(ModuleLocalType.FRIEND);
    const ui = g.UIManager.ins, ids = g.CommonUICfgId;
    if (owner() !== role || !friend) throw Error('好友模块未就绪');
    const list = friend.getFriendListCache().filter(row => row && String(row.id) !== role);
    if (args.op === 'friends') {
      let opened = false;
      if (args.open && !ui.findOpen(ids.FriendUI) && ui.findOpen(ids.MainUI) && !active() &&
          !friend.competitionStarting && !BattleManager.ins.inBattle()) {
        // Same entry as the lobby friend button. The list arrives after FriendUI requests it.
        await ui.openAwaitLoad(ids.FriendUI);
        opened = true;
        for (let i = 0; i < 30 && !friend.getFriendListCache().length; i++)
          await new Promise(resolve => setTimeout(resolve, 100));
      }
      const rows = opened ? friend.getFriendListCache().filter(row => row && String(row.id) !== role) : list;
      const friends=new Set(rows.map(row=>String(row.id)));
      return {role, version:battleVersion(), opened, profiles:passiveFormations(cfg,args.known,friends),
        rows:rows.map(row => ({id:String(row.id), name:row.name, server:row.sName, power:row.fightPower}))};
    }
    if (args.op === 'preview') {
      // Open the same detail page the game opens when the friend's avatar is clicked
      // (head-icon addClickDetail -> Setting(false, id)). The page sends its own request;
      // the passive hook keeps a copy, and we close the page once that copy arrives.
      const row = list.find(item => String(item.id) === args.target);
      if (!row) throw Error('好友已变化，请重新打开好友列表');
      if (!ui.findOpen(ids.FriendUI)) throw Error('请在游戏中打开好友列表');
      const store = g.__e0e1Passive;
      if (!store?.replies || !ids.Setting) return {profile:null, message:'被动截获未就绪，未读取鬼仆配置'};
      if (ui.findOpen(ids.Setting)) return {profile:null, message:'游戏内已打开玩家详情，未读取鬼仆配置'};
      const account = role + ':' + Number(g.ROLE.legion?.legionId || 0);
      const started = Date.now();
      const captured = () => Array.from(store.replies.values()).reverse().find(entry =>
        entry.cmd === 'game_getrolepreviewinfo' && entry.account === account && entry.at >= started &&
        String(entry.params?.targetId) === args.target);
      await ui.openAwaitLoad(ids.Setting, false, row.id);
      let entry = captured();
      for (let i = 0; i < 50 && !entry; i++) {
        await new Promise(resolve => setTimeout(resolve, 100));
        entry = captured();
      }
      try { ui.close(ids.Setting); } catch (_) {}
      if (owner() !== role) throw Error('角色已切换');
      const preview = entry?.data?.preview;
      if (String(preview?.id) !== args.target) return {profile:null, message:'未截获好友详情'};
      const profile = previewFormation(preview, cfg, entry.at);
      return {profile, message:profile ? '已读取鬼仆配置' : '好友隐藏了鬼仆阵法或阵位不完整'};
    }
    const target = args.target;
    const row = list.find(item => String(item.id) === target);
    if (!row && !args.snapshot) throw Error('好友已变化，请重新打开好友列表');
    if (args.op==='inspectFriend') {
      const team=restoreData(args.snapshot,defs,target).rightTeam;
      return describe({leftTeam:team,rightTeam:team},battleHelper,cfg,friendMeta(team,args.profile));
    }
    if (args.op==='inspect') return describe(restoreData(args.snapshot,defs,target),battleHelper,cfg,snapshotMeta(args));
    if (args.op === 'books') {
      if (!args.snapshot) return previewBooks(target, cfg);
      const data = restoreData(args.snapshot, defs, target);
      return {left:books(data.leftTeam,battleHelper,cfg), right:books(data.rightTeam,battleHelper,cfg)};
    }
    if (active() && (job.role !== role || Date.now() > job.expires)) finish(job, '对局已过期');
    if (active() || friend.competitionStarting || BattleManager.ins.inBattle() ||
        ui.findOpen(ids.FriendCompetitionDeployUI) || ui.findOpen(ids.FriendCompetitionBattleResultUI))
      throw Error('请先结束当前战斗或关闭布阵、结算界面');
    if (!ui.findOpen(ids.MainUI) && !ui.findOpen(ids.FriendUI)) throw Error('请先返回大厅');
    const run = {role, target, id:args.id, done:false, expires:Date.now()+360000};
    if (args.op === 'capture') {
      if (!row) throw Error('请先在游戏中打开好友列表');
      if (!ui.findOpen(ids.FriendUI)) throw Error('请在游戏中打开好友列表');
      const [{roleHelper},{CommonUnlockFunctionType},cards] = await Promise.all([
        load('role-helper'),load('common-unlock-button'),load('system-mine-special-card-logic')]);
      if (!roleHelper.getModulesUnlock(CommonUnlockFunctionType.FRIENDS_BATTLE)) throw Error('好友切磋尚未解锁');
      if (owner() !== role || active()) throw Error('角色或对局已变化');
      job = run;
      run.message = '正在使用当前布阵发起切磋';
      capture(friend, run, defs, cards, cfg);
      try {
        const deploy = await ui.openAwaitLoad(ids.FriendCompetitionDeployUI, row.id);
        deploy?.viewParams?.waitAfterClose?.then(() => {
          if (!friend.competitionStarting && run.restore &&
              job === run && !run.done) finish(run,'已取消布阵');
        });
        if (typeof deploy?.onStartBattleClick !== 'function') throw Error('未找到发起切磋按钮');
        // Cocos start() initializes the selected plans before the next frame.
        deploy.scheduleOnce(() => {
          if (!run.restore || run.done || job !== run || friend.competitionStarting) return;
          try {
            if (owner() !== role || String(deploy.targetId) !== target || !deploy.viewParams.valid)
              throw Error('布阵对象已变化');
            deploy.onStartBattleClick();
            if (run.restore && !friend.competitionStarting)
              run.message = '请查看游戏内冷却提示或组队确认，未开始时可手动点击切磋';
          } catch (error) { finish(run, String(error)); }
        }, 0);
      } catch (error) {
        finish(run, String(error));
        throw error;
      }
    } else if (args.op === 'simulate') {
      if (args.replaySeed) {
        run.frameLag = bounded(args.frameLag ?? 0, 32, -32);
        args = {...args, mode:'goodFriend', leftSnapshot:null, left:{}, right:{}, mirror:false, fast:true, count:1};
      }
      const count = args.count ?? 1;
      bounded(count,500,1);
      if (args.streak) {
        if ((args.mode||'season')!=='season' || args.replaySeed) throw Error('连战仅支持血月规则');
        streakCosts(args.streak);
      }
      const rule=battleHelper.getPvpCfg(defs.EBattleType[args.mode||'season']);
      if (!rule) throw Error('当前版本无此规则');
      run.rules=[rule.PVPInitScore,rule.PVPInitVariable,rule.PVPBaseBonus,rule.PVPLimitTime];
      job = run;
      run.message = '本地模拟进行中';
      if (count > 1 || args.fast || args.streak) {
        run.batch=true;
        run.expires+=count*10000*(args.streak ? STREAK_LIMIT : 1);
        batch(run,defs,battleHelper,cfg,args,ui,BattleManager.ins).catch(error =>
          finish(run, '已完成 ' + run.rounds.length + '/' + count + '，模拟中止：' + error));
      } else {
        try {
          const data = prepare(args,defs,cfg);
          if (args.seed!=null) seedBattle(data, roundSeed(args.seed,0));
          simulate(run,data,defs,battleHelper,cfg,args,ui).catch(error => finish(run, String(error)));
        } catch (error) { finish(run, String(error)); }
      }
    } else throw Error('未知模拟操作');
    return {message:run.message};
  }
  command.stop = () => {
    if (active()) finish(job, '辅助已退出');
    job = null;
  };
  return command;
}
