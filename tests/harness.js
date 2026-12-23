// Exécute static/app.js hors navigateur. Usage : node harness.js < demande.json
// Demande : {data, forms, confirm, api, code}. `code` est le corps d'une fonction async évaluée
// dans la portée d'app.js ; sa valeur de retour repart en JSON sur la sortie standard.
//   forms   : valeurs saisies dans les popups successives (les champs absents gardent le préremplissage)
//   confirm : réponse aux demandes de confirmation (true par défaut)
//   api     : réponses de fetch par URL
// Journal disponible dans `code` : LOG = {toasts, confirms, errors, forms, calls}
const fs=require('fs'),path=require('path'),vm=require('vm');
const req=JSON.parse(fs.readFileSync(0,'utf8'));

const LOG={toasts:[],confirms:[],errors:[],forms:[],calls:[]};
const elements={};
const element=()=>({style:{},innerHTML:'',textContent:'',value:'',setAttribute(){},appendChild(){},
  removeChild(){},remove(){},insertAdjacentHTML(){},click(){},focus(){},addEventListener(){}});
const reply=body=>({ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(body))});
const context=vm.createContext({
  console,LOG,REQ:req,setTimeout:()=>0,clearTimeout(){},URL,Blob:class{},
  localStorage:{getItem:()=>null,setItem(){}},
  window:{innerWidth:1280},
  document:{documentElement:element(),body:element(),addEventListener(){},removeEventListener(){},
    getElementById:id=>elements[id]||(elements[id]=element()),
    querySelector:()=>null,querySelectorAll:()=>[],createElement:element},
  fetch:async(url,opts)=>{
    LOG.calls.push((opts&&opts.method||'GET')+' '+url);
    if(url==='/api/data'&&!(opts&&opts.method))return reply(req.data);
    if(req.api&&url in req.api)return reply(req.api[url]);
    return reply({ok:true});
  }
});
vm.runInContext(fs.readFileSync(path.join(__dirname,'..','static','app.js'),'utf8'),context,{filename:'app.js'});
// Les popups et messages sont remplacés ; la validation reste celle de l'application.
vm.runInContext(`
  toast=msg=>{LOG.toasts.push(msg);};
  showConfirm=async msg=>{LOG.confirms.push(msg);return REQ.confirm!==false;};
  showForm=async cfg=>{
    LOG.forms.push({title:cfg.title,fields:cfg.fields.map(f=>f.key),
      values:Object.fromEntries(cfg.fields.map(f=>[f.key,String(f.value)]))});
    const typed=(REQ.forms||[]).shift()||{};
    const vals={};
    cfg.fields.filter(f=>f.type!=='static').forEach(f=>{vals[f.key]=String(f.key in typed?typed[f.key]:f.value);});
    const err=cfg.validate?cfg.validate(vals):null;
    if(err){LOG.errors.push(err);return null;}
    return vals;
  };
`,context);
(async()=>{
  await new Promise(r=>setImmediate(r));
  const out=await vm.runInContext('(async()=>{await loadData();'+req.code+'\n})()',context);
  process.stdout.write(JSON.stringify(out===undefined?null:out));
})().catch(e=>{console.error(e.stack||e);process.exit(1);});
