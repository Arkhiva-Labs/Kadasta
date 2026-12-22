// Control only a fresh, explicitly owned Chromium data directory. No native Ego
// daemon, existing TaskSpace, account/profile API or personal browser connection.
import fs from 'node:fs';
import path from 'node:path';
const [rootArgument,url,pidArgument]=process.argv.slice(2);
const root=fs.realpathSync(rootArgument);
if(!root.toLowerCase().includes(path.sep+'work'+path.sep+'matched-ram'+path.sep))throw new Error('Unexpected test root');
const marker=JSON.parse(fs.readFileSync(path.join(root,'matched-owner.json'),'utf8'));
if(marker.kind!=='kadasta-ego-matched/1')throw new Error('Missing owned root marker');
if(!url.startsWith('http://127.0.0.1:'))throw new Error('Only loopback fixture URL allowed');
const expectedPids=JSON.parse(pidArgument);
if(!Array.isArray(expectedPids)||!expectedPids.length||expectedPids.some(p=>!Number.isSafeInteger(p)||p<1))throw new Error('Invalid owned process set');
if(!fs.existsSync(path.join(root,'Local State')))throw new Error('No state in the new root');
const profileDirectories=fs.readdirSync(root,{withFileTypes:true}).filter(e=>e.isDirectory()&&fs.existsSync(path.join(root,e.name,'Preferences'))).map(e=>fs.realpathSync(path.join(root,e.name)));
if(!profileDirectories.length||profileDirectories.some(p=>!p.toLowerCase().startsWith(root.toLowerCase()+path.sep)))throw new Error('No initialized profile inside the owned root');
const active=fs.readFileSync(path.join(root,'DevToolsActivePort'),'utf8').trim().split(/\r?\n/);
const port=Number(active[0]);
if(!Number.isInteger(port)||port<1||port>65535||!/^\/devtools\/browser\/[a-zA-Z0-9-]+$/.test(active[1]))throw new Error('Invalid owned debugger endpoint');
let sequence=0;
const pending=new Map();
const websocket=new WebSocket(`ws://127.0.0.1:${port}${active[1]}`);
await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(new Error('Owned CDP connection deadline')),2000);websocket.addEventListener('open',()=>{clearTimeout(timer);resolve()},{once:true});websocket.addEventListener('error',reject,{once:true})});
websocket.addEventListener('message',event=>{let value;try{value=JSON.parse(event.data)}catch{return}if(!pending.has(value.id))return;const p=pending.get(value.id);pending.delete(value.id);clearTimeout(p.timer);if(value.error)p.reject(new Error(JSON.stringify(value.error)));else p.resolve(value.result)});
function send(method,params={},sessionId){return new Promise((resolve,reject)=>{const id=++sequence;const timer=setTimeout(()=>{pending.delete(id);reject(new Error(`CDP deadline: ${method}`))},2000);pending.set(id,{resolve,reject,timer});websocket.send(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})}))})}
try{
 const version=await send('Browser.getVersion');
 const processInfo=await send('SystemInfo.getProcessInfo');
 const browsers=processInfo.processInfo.filter(p=>p.type==='browser');
 if(browsers.length!==1||!expectedPids.includes(Number(browsers[0].id)))throw new Error('Debugger browser PID is outside the new owned process set');
 const targets=await send('Target.getTargets');
 const pages=targets.targetInfos.filter(t=>t.type==='page');
 if(pages.length!==1||pages[0].url!=='about:blank')throw new Error('Expected exactly one newly launched blank page; refusing arbitrary target selection');
 const {sessionId}=await send('Target.attachToTarget',{targetId:pages[0].targetId,flatten:true});
 await send('Page.navigate',{url},sessionId);
 console.log(JSON.stringify({success:true,profileDirectories,root,port,browserPid:Number(browsers[0].id),browserVersion:version,initialBlankTargets:pages.length,targetId:pages[0].targetId}));
}finally{websocket.close();for(const p of pending.values())clearTimeout(p.timer);pending.clear()}
