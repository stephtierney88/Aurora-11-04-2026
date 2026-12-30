/* Original axial turbine. Positions in model units. No page access or frame loop. */
(function (root) {
"use strict";
const tau = Math.PI * 2;
const T = root.THREE;
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

function studio() {
  // A small procedural reflection map with a warm key and cool strip lights.
  const w=256, h=128, rgb = new Uint8Array(w*h*4);
  for (let y=0;y<h;y++) for(let x=0;x<w;x++) {
    const i=(y*w+x)*4, v=y/h, u=x/w;
    const belt=(v>.55 && v<.77) || (v>.26 && v<.34);
    const strip=[.11,.37,.68,.81].some(s=>Math.abs(s-u)<.035) && v>.3 && v<.83;
    const a=strip?250:belt?162:26+v*46;
    rgb.set([a*(u>.56?.86:.99),Math.min(255,a*1.03),Math.min(255,a*1.17),255],i);
  }
  const map = new T.DataTexture(rgb,w,h,T.RGBAFormat);
  map.colorSpace=T.SRGBColorSpace;
  map.mapping=T.EquirectangularReflectionMapping;
  map.needsUpdate=true;
  return map;
}

function current() {
  // A family of ribbons around the shaft. Position changes smoothly through
  // the fixed and rotating stages. The water is illustrative, not a CFD solve.
  const positions=[], indexes=[];
  const samples=126;
  for(let i=0;i<25;i++) {
    for(let j=0;j<=samples;j++) {
      const n=positions.length/3;
      for(const side of [-1,1]) positions.push(j/samples,i,side);
      if(j<samples) indexes.push(n,n+1,n+2,n+2,n+1,n+3);
    }
  }
  const fields=new T.BufferGeometry();
  fields.setAttribute('position',new T.Float32BufferAttribute(positions,3));
  fields.setIndex(indexes);
  const material=new T.ShaderMaterial({
    transparent:true, depthWrite:false, side:T.DoubleSide,
    uniforms:{advance:{value:0}, strength:{value:.7}, space:{value:0}},
    vertexShader:`
      uniform float advance;
      uniform float space;
      varying float phase,edge,where,band;
      void main(){
        float s=position.x;
        float lane=position.y;
        where=s;
        edge=position.z;
        band=fract(lane*.38197);
        float radius=.76+band*.63;
        float x=mix(-3.16-.76*space,3.05+.76*space,s);
        float y0=-1.26-.52*space;
        float y1=.22+.23*space;
        float swirl=smoothstep(y0-.4,y0+.46,x);
        float recovery=smoothstep(y1-.48,y1+.4,x);
        float t=lane*2.399963-.32*swirl-1.05*clamp(x-y0,0.,y1-y0)
            +.12*recovery+.028*sin(4.*x+lane+advance*1.5);
        phase=3.*s-advance*(.73+.29*band)+lane*.122;
        vec4 mv=modelViewMatrix*vec4(x,cos(t)*radius,sin(t)*radius,1.);
        mv.y+=edge*(.008+.012*band);
        gl_Position=projectionMatrix*mv;
      }`,
    fragmentShader:`
      uniform float strength;
      varying float phase,edge,where,band;
      void main(){
        float p=fract(phase);
        float head=smoothstep(.78,.975,p)*(1.-smoothstep(.975,1.,p));
        float inner=smoothstep(.30,1.,p);
        float a=(.09+.26*inner+.64*head)*(1.-smoothstep(.64,1.,abs(edge)));
        a*=smoothstep(0.,.09,where)*(1.-smoothstep(.86,1.,where));
        a*=min(1.,strength*3.)*(.5+.6*strength);
        vec3 color=mix(vec3(.06,.63,.90),vec3(.48,.96,1.),band*.75+head*.6);
        gl_FragColor=vec4(color,a);
      }`
  });
  material.forceSinglePass=true;
  const mesh=new T.Mesh(fields,material);
  mesh.frustumCulled=false;
  mesh.renderOrder=3;
  return mesh;
}

// Python samples a single rigid transform per part. Convert translations
// to the model's native units without changing the size of the geometry.
function motion(s,key,unit) {
  if(!s.transforms || !Object.prototype.hasOwnProperty.call(s.transforms,key))return null;
  const m=new T.Matrix4().set(...s.transforms[key],0,0,0,1);
  m.elements[12]*=unit;
  m.elements[13]*=unit;
  m.elements[14]*=unit;
  return m;
}

function applyMotion(s,key,object,unit) {
  const extra=motion(s,key,unit);
  object.matrixAutoUpdate=!extra;
  if(extra){
    // Rebuild from the authored pose every frame. Never accumulate a second
    // copy of a transform when paused or after the same settings are painted.
    object.updateMatrix();
    object.matrix.premultiply(extra);
  }
}

function assembly(data, scene) {
  // Only the launcher's bounded, numeric Blender export reaches this function.
  // Everything shares one coordinate space, including pieces with different origins.
  const model=new T.Group(), pieces=new Map();
  scene.add(model);
  model.visible=false;
  for (const item of data.meshes) {
    if(!pieces.has(item.layer)){
      const object=new T.Group();
      model.add(object);
      pieces.set(item.layer,{object});
    }
    const g=new T.BufferGeometry();
    g.setAttribute("position",new T.Float32BufferAttribute(item.vertices,3));
    g.setAttribute("normal",new T.Float32BufferAttribute(item.normals,3));
    g.setIndex(item.indices);
    const material=new T.MeshStandardMaterial({color:item.color,metalness:.53,roughness:.32,side:T.DoubleSide});
    pieces.get(item.layer).object.add(new T.Mesh(g,material));
  }
  const bounds=new T.Box3().setFromObject(model);
  const centre=bounds.getCenter(new T.Vector3());
  const scale=2/bounds.getSize(new T.Vector3()).length();
  for (const piece of pieces.values()){
    const obj=piece.object, point=new T.Box3().setFromObject(obj).getCenter(new T.Vector3());
    for(const child of obj.children)child.position.sub(point);
    piece.origin=point.sub(centre);
  }
  model.scale.setScalar(scale);
  function pose(s){
    model.rotation.set(0,0,0);
    for(const [key,piece] of pieces){
      const part=piece.object;
      part.visible=!!s.layers[key];
      part.position.copy(piece.origin).multiplyScalar(1+s.explode*.008);
      part.rotation.set(0,0,0);
      if(key===s.drive)part.rotation[s.axis]=s.turn;
      applyMotion(s,key,part,(1+s.explode*.008)/(100*scale));
    }
    if(s.drive==="all")model.rotation[s.axis]=s.turn;
    return model;
  }
  function points(camera,observe) {
    return Object.fromEntries(Array.from(pieces,([key,piece])=>{
      const p=piece.object.getWorldPosition(new T.Vector3());
      observe(key,p);
      p.project(camera);
      return [key,[.5+.5*p.x,.5-.5*p.y]];
    }));
  }
  return {model,pose,points};
}

function drawing(scene){
  const model=new T.Group(),parts=new Map();
  model.scale.setScalar(.01);
  model.visible=false;
  scene.add(model);
  const axis={x:new T.Vector3(1,0,0),y:new T.Vector3(0,1,0),z:new T.Vector3(0,0,1)};
  function destroy(k,p){
    model.remove(p.mesh);
    p.mesh.geometry.dispose();p.mesh.material.dispose();p.mesh.dispose();parts.delete(k);
  }
  function object(spec,signature){
    const n=spec.n,centre=new T.Vector3(...n.slice(0,3));
    let g;
    switch(spec.shape){
      case "ball":g=new T.SphereGeometry(n[3],36,20);break;
      case "block":g=new T.BoxGeometry(n[3],n[4],n[5]);break;
      case "hoop":g=new T.TorusGeometry(n[3],n[4],12,80);break;
      case "rod":{
        const end=new T.Vector3(...n.slice(3,6)),dir=end.clone().sub(centre);
        g=new T.CylinderGeometry(n[6],n[6],dir.length(),32);
        g.applyQuaternion(new T.Quaternion().setFromUnitVectors(axis.y,dir.normalize()));
        centre.add(end).multiplyScalar(.5);break;
      }
      case "stroke":{
        const vertices=[];
        for(let i=0;i<n.length;i+=3)vertices.push(new T.Vector3(...n.slice(i,i+3)));
        const curve=new T.CatmullRomCurve3(vertices);
        g=new T.TubeGeometry(curve,Math.max(48,vertices.length*12),1.7,10,false);
        centre.copy(curve.getPointAt(.5));
        g.translate(-centre.x,-centre.y,-centre.z);break;
      }
      default:throw Error("Unknown solid");
    }
    const m=new T.MeshStandardMaterial({color:spec.color,metalness:.30,roughness:.28});
    const item=new T.InstancedMesh(g,m,24);
    item.frustumCulled=false;
    model.add(item);
    const part={mesh:item,centre,signature,spot:new T.Vector3()};
    parts.set(spec.id,part);return part;
  }
  function pose(s){
    const chosen=new Set(s.solids.map(p=>p.id));
    for(const [key,part] of parts)if(!chosen.has(key))destroy(key,part);
    const local=new T.Matrix4(),radial=new T.Matrix4(),scale=new T.Matrix4();
    model.rotation.set(0,0,0);
    if(s.drive==="all")model.rotation[s.axis]=s.turn;
    for(const spec of s.solids){
      const sig=JSON.stringify([spec.shape,spec.n,spec.color]);
      let part=parts.get(spec.id);
      if(part && part.signature!==sig){destroy(spec.id,part);part=null;}
      if(!part)part=object(spec,sig);
      const mesh=part.mesh;
      mesh.visible=s.layers[spec.id];
      mesh.count=spec.copies;
      const grow=spec.fraction*spec.fraction*(3-2*spec.fraction);
      const amount=spec.shape==="stroke"?1:Math.max(.0001,grow);
      if(spec.shape==="stroke"){
        mesh.geometry.setDrawRange(0,3*Math.floor(mesh.geometry.index.count*grow/3));
      }
      const origin=part.centre.clone().add(new T.Vector3(...spec.offset)).multiplyScalar(1+s.explode*.006);
      const extra=motion(s,spec.id,1+s.explode*.006);
      scale.makeScale(amount,amount,amount);
      for(let j=0;j<mesh.count;j++){
        const phase=tau*j/spec.total;
        local.makeTranslation(origin.x,origin.y,origin.z).multiply(scale);
        radial.makeRotationAxis(axis[spec.axis],phase);local.premultiply(radial);
        if(spec.id===s.drive)local.premultiply(radial.makeRotationAxis(axis[s.axis],s.turn));
        if(extra)local.premultiply(extra);
        mesh.setMatrixAt(j,local);
        if(j===0)part.spot.setFromMatrixPosition(local);
      }
      mesh.instanceMatrix.needsUpdate=true;
    }
  }
  function points(camera,observe){
    return Object.fromEntries(Array.from(parts,([key,part])=>{
      const q=part.spot.clone().applyMatrix4(model.matrixWorld);
      observe(key,q);
      q.project(camera);
      return [key,[(1+q.x)/2,(1-q.y)/2]];
    }));
  }
  return {model,pose,points};
}

function create(canvas, asset, imported=null) {
  if (asset.format!=='cinder-foil-v1') throw Error("Unknown rotor data");
  const renderer=new T.WebGLRenderer({canvas, alpha:true, antialias:true, premultipliedAlpha:true,
    powerPreference:'high-performance', preserveDrawingBuffer:true});
  renderer.setClearColor(0,0);
  renderer.outputColorSpace=T.SRGBColorSpace;
  const scene=new T.Scene();
  // One outer rigid transform. Lights and camera remain in world space.
  const root=new T.Group();
  root.matrixAutoUpdate=false;
  scene.add(root);
  const sketch=drawing(root);
  const external=imported?assembly(imported,root):null;
  scene.environment=studio();
  scene.environmentIntensity=1.08;
  const camera=new T.OrthographicCamera(-4,4,2.5,-2.5,.1,60);
  const groups={};
  const makeGroup=(id,parent=root)=>{
    const node=new T.Group();node.name=id;parent.add(node);
    groups[id]=node;return node;
  };
  const guide=makeGroup("guide"), runner=makeGroup("runner"),shaft=makeGroup("shaft");
  const housing=makeGroup("housing"),flow=makeGroup("water");
  const water=current();flow.add(water);
  const material=(color,metalness,roughness)=>new T.MeshStandardMaterial({color,metalness,roughness});
  const brass=material(0xf7a736,.72,.24), bronze=material(0xb85e20,.73,.29),
    chrome=material(0xd6e4eb,.85,.19), steel=material(0x7798aa,.78,.31),
    deep=material(0x172f43,.54,.29), copper=material(0xd09551,.68,.32),
    teal=material(0x21a99f,.58,.32),darkTeal=material(0x15615e,.58,.25);
  function mesh(parent,geo,mat,x=0){
    const m=new T.Mesh(geo,mat);
    m.position.x=x;parent.add(m);return m;
  }
  function turned(parent,profile,mat){
    const lathe=new T.LatheGeometry(profile.map(([x,r])=>new T.Vector2(r,x)),72);
    lathe.rotateZ(-Math.PI/2);
    return mesh(parent,lathe,mat);
  }
  function cylinder(parent,x,r,len,mat,segments=64){
    const g=new T.CylinderGeometry(r,r,len,segments);
    g.rotateZ(-Math.PI/2);return mesh(parent,g,mat,x);
  }
  function ring(parent,x,r,t,mat,arc=tau){
    const g=new T.TorusGeometry(r,t,10,82,arc);
    g.rotateY(Math.PI/2);
    return mesh(parent,g,mat,x);
  }
  function fasteners(parent,x,r,count,mat,radius=.04){
    const g=new T.CylinderGeometry(radius,radius,radius*.72,6); g.rotateZ(-Math.PI/2);
    const studs=new T.InstancedMesh(g,mat,count);
    const transform=new T.Group();
    for(let j=0;j<count;j++){
      const a=tau*j/count;
      transform.position.set(x,Math.cos(a)*r,Math.sin(a)*r);
      transform.rotation.x=a;transform.updateMatrix();
      studs.setMatrixAt(j,transform.matrix);
    }
    parent.add(studs);
  }
  // These two foil profiles were exported from real Blender meshes. Reuse
  // the vertex buffers and rotate the whole runner about the mechanical axis.
  const foils={};
  for(const [k,group,metal] of [["runner",runner,brass],["guide",guide,teal]]){
    const p=asset.parts[k],g=new T.BufferGeometry();
    g.setAttribute('position',new T.Float32BufferAttribute(p.positions,3));
    g.setAttribute('normal',new T.Float32BufferAttribute(p.normals,3));
    g.setIndex(p.indices);g.computeBoundingSphere();
    const batch=foils[k]=new T.InstancedMesh(g,metal,p.blades);
    for(let i=0;i<p.blades;i++)batch.setMatrixAt(i,new T.Matrix4().makeRotationX(tau*i/p.blades));
    batch.instanceMatrix.needsUpdate=true;
    group.add(batch);
  }
  turned(guide,[[-1.10,.015],[-1.08,.17],[-1,.305],[-.88,.405],[-.77,.455],
      [-.58,.485],[.26,.485],[.30,.46],[.30,.02]],steel);
  cylinder(guide,-.115,.495,.59,darkTeal);
  ring(guide,-.48,.484,.022,chrome);ring(guide,-.57,.482,.012,deep);
  ring(guide,.205,.49,.018,chrome);
  turned(runner,[[-.58,.012],[-.58,.28],[-.50,.406],[-.40,.48],[-.32,.50],
    [.34,.50],[.46,.46],[.55,.34],[.57,.19],[.57,.005]],bronze);
  cylinder(runner,-.424,.45,.099,brass);ring(runner,-.492,.413,.027,chrome);
  cylinder(runner,.39,.49,.056,deep);ring(runner,.44,.461,.026,brass);
  cylinder(runner,-.544,.265,.12,deep);ring(runner,-.60,.245,.017,steel);
  fasteners(runner,-.489,.354,12,chrome,.029);
  fasteners(runner,.496,.366,12,steel,.026);
  const shaftBody=cylinder(shaft,.25,.18,5.04,chrome);
  const end=makeGroup('end',shaft);
  turned(end,[[-.56,.183],[-.5,.25],[-.42,.283],[-.2,.283],[-.14,.334],[.22,.334],
    [.27,.268],[.33,.23],[.33,.018]],deep);
  cylinder(end,.14,.353,.11,brass);
  ring(end,-.13,.325,.038,steel);
  cylinder(end,.44,.205,.48,steel);
  cylinder(end,.682,.143,.021,deep);
  ring(end,.667,.19,.011,chrome);
  const keyway=mesh(end,new T.BoxGeometry(.46,.045,.082),brass,.41);
  keyway.position.y=.21;
  const shroud=material(0x6290a3,.61,.30);
  shroud.side=T.DoubleSide;
  const arc=3.13;
  // A longitudinal cutaway exposes the runner. Keep a small lip on the cut.
  const shell=mesh(housing,new T.CylinderGeometry(1.555,1.555,3.47,88,1,true,1.64,arc),shroud,-.42);
  shell.rotation.z=-Math.PI/2;
  const rims=[];
  for(const x of [-2.16,1.32]){
    const flange=makeGroup('flange'+rims.length,housing);
    flange.position.x=x;
    ring(flange,0,1.585,.053,chrome);
    ring(flange,-.03,1.50,.027,deep);
    ring(flange,.07,1.589,.025,teal);
    const plate=new T.RingGeometry(1.52,1.725,88);
    plate.rotateY(Math.PI/2);
    const p=mesh(flange,plate,steel);p.material.side=T.DoubleSide;
    fasteners(flange,-.026,1.65,24,chrome,.041);
    fasteners(flange,.026,1.65,24,chrome,.041);
    rims.push(flange);
  }
  for (const y of [-1,1]) {
    const edge=mesh(housing,new T.BoxGeometry(3.48,.043,.042),chrome,-.42);
    edge.position.y=1.556*y;edge.position.z=-.093;
  }
  const ambient=new T.HemisphereLight(0xe9f6ff,0x364456,1.28);scene.add(ambient);
  for(const [c,i,x,y,z] of [[0xfff6de,2.55,-6,5,4],[0x9ee4ff,2.5,2,5,-7],[0xffdec4,1,3,-4,3],[0xd9ebff,1.2,7,3,3]]){
    const light=new T.DirectionalLight(c,i);
    light.position.set(x,y,z);scene.add(light);
  }
  let width=0,height=0,disposed=false,measured=null;
  function resize(w,h){
    if(!Number.isInteger(w)||!Number.isInteger(h)||w<1||h<1||w*h>6000000)throw Error("Invalid size");
    if(w!==width||h!==height){width=w;height=h;renderer.setSize(w,h,false);}
  }
  function render(s) {
    if(disposed||renderer.getContext().isContextLost()) throw Error("WebGL context unavailable");
    const e=s.explode/100;
    const aspect=width/height;
    const pitch=s.pitch*Math.PI/180, yaw=s.yaw*Math.PI/180;
    camera.position.set(-Math.sin(yaw)*Math.cos(pitch)*11,11*Math.sin(pitch),11*Math.cos(yaw)*Math.cos(pitch));
    camera.lookAt(0,0,0);
    // Project the support of each rotating cylinder on both camera axes.
    // The exposed flanges travel farther than the rotor in exploded views.
    const sy=Math.sin(yaw),cy=Math.cos(yaw),sp=Math.sin(pitch),cp=Math.cos(pitch);
    function extent(x,r,lift=0) {
      const ax=Math.abs(sy*sp);
      const halfH=x*ax+r*Math.sqrt(Math.max(0,1-ax*ax))+lift*cp;
      return Math.max(x*Math.abs(cy)+r*Math.abs(sy), halfH*aspect);
    }
    const support=Math.max(extent(2.22*(1+.36*e),1.73,e*.33),extent(3.18+.76*e,1.43),
                            extent(2.9+.72*e,.4));
    const custom=s.model==="mesh",free=s.model==="sketch";
    const unit=free ? .01*(1+.6*e) : custom ? .01*(1+.8*e) : 1;
    const outer=motion(s,"all",unit);
    if(outer)root.matrix.copy(outer);else root.matrix.identity();
    root.matrixWorldNeedsUpdate=true;
    measured=null;
    function observe(key,point){
      if(s.trace===key)measured=point.toArray();
    }
    const half=(free?Math.max(1,aspect)*1.05:custom?Math.max(1,aspect)*(1.055+.8*e):Math.max(3.59+e*.8,(2.10+e*.25)*aspect,support*1.045))/s.zoom;
    camera.left=-half;camera.right=half;camera.top=half/aspect;camera.bottom=-half/aspect;
    camera.updateProjectionMatrix();
    const stage=s.stage??1;
    const partStart={shaft:0,runner:.12,guide:.48,housing:.72,water:.85};
    for (const [id,start] of Object.entries(partStart))groups[id].visible=!custom&&!free&&s.layers[id]&&stage>=start;
    sketch.model.visible=free;
    if(external)external.model.visible=custom;
    if(free){
      sketch.pose(s);
      renderer.render(scene,camera);
      return sketch.points(camera,observe);
    }
    if(custom){
      if(!external)throw Error("Load a mesh before displaying one");
      external.pose(s);
      renderer.render(scene,camera);
      return external.points(camera,observe);
    }
    const ease=t=>{t=clamp(t,0,1);return t*t*(3-2*t)};
    shaft.scale.x=.06+.94*ease(stage/.15);
    runner.scale.setScalar(.01+.99*ease((stage-.12)/.10));
    guide.scale.setScalar(.01+.99*ease((stage-.48)/.13));
    foils.runner.count=clamp(1+Math.floor((stage-.24)/.044),0,6);
    foils.guide.count=clamp(1+Math.floor((stage-.55)/.014),0,12);
    guide.position.x=-1.26-.54*e;runner.position.x=.22+.30*e;
    runner.rotation.x=shaft.rotation.x=-s.turn;
    end.position.x=2.17+.72*e;
    shaftBody.scale.x=1+e*.29;
    housing.scale.x=(1+e*.36)*(.08+.92*ease((stage-.72)/.14));housing.position.y=-.33*e;
    for(const key of ["runner","guide","shaft","housing"])applyMotion(s,key,groups[key],1);
    water.material.uniforms.advance.value=s.travel;
    water.material.uniforms.strength.value=s.flow/100*ease((stage-.85)/.15);
    water.material.uniforms.space.value=e;
    renderer.render(scene,camera);
    function attached(node,local){
      const world=local.applyMatrix4(node.matrixWorld);
      observe(node===foils.runner?"blade":node.name,world);
      const p=world.project(camera);
      return [(.5+.5*p.x),(.5-.5*p.y)];
    }
    const foil=foils.runner.geometry.attributes.position;
    // One physical point on instance zero, halfway along its chord at 75% span.
    const bladePoint=new T.Vector3().fromBufferAttribute(foil,9*36+9);
    bladePoint.lerp(new T.Vector3().fromBufferAttribute(foil,9*36+27),.5);
    const points={runner:attached(runner,new T.Vector3(0,.37,.16)),blade:attached(foils.runner,bladePoint),
       guide:attached(guide,new T.Vector3(0,-.94,.32)),shaft:attached(shaft,new T.Vector3(end.position.x,.19,.08)),
       housing:attached(housing,new T.Vector3(-2.10,1.54,0)),water:attached(flow,new T.Vector3(-2.70-.55*e,.74,.14))};
    for(const key of Object.keys(points)){
      if(!groups[key==="blade"?"runner":key].visible || (key==="blade" && foils.runner.count===0)) delete points[key];
    }
    return points;
  }
  function dispose(){
    if(disposed)return;
    disposed=true;
    const materials=new Set(),geometries=new Set();
    scene.traverse(m=>{if(m.material)materials.add(m.material);if(m.geometry)geometries.add(m.geometry);
      if(m.isInstancedMesh)m.dispose()});
    for(const obj of [...materials,...geometries,scene.environment])obj.dispose();
    renderer.dispose();renderer.forceContextLoss();
  }
  resize(720,450);
  return {render,resize,dispose,probe:()=>measured};
}
root.Riverlight={create};
})(globalThis);
