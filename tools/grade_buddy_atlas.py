"""Offline asset build using the pinned Scene Look renderer from an optional local AGB checkout."""

import argparse
import base64
from contextlib import ExitStack
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile

from PIL import Image

SOURCES = {
    "runtime-game-kit-template-commons-catalog.js": "467E6C3FBC363D1CE35ECEC4C508ABDAC502CC011BC08582AE59B1E47769172C",
    "runtime-scene-look.js": "8CA45A08B90B93185CB73E141D64824E1F387B7BE26441BC85040776113329E5",
    "runtime-scene-look-renderer.js": "A0B32D3E77DD2DB683B3596963711454AB01FFCEA591028EFBF97D6F70EFA486",
}


def grade(agb, source, target, tint, strength):
    from playwright.sync_api import sync_playwright

    host = agb / "tools"
    if target.suffix.lower() != ".png" or target.exists():
        raise ValueError("Choose a new PNG.")
    settings = dict(
        kind="agb-scene-look-v1",
        exposure=0.31,
        saturation=1.25,
        tint=tint,
        tintMix=strength,
        vignette=0.08,
        amount=1,
    )
    scripts = []
    for key, h in SOURCES.items():
        data = (host / key).read_bytes()
        if hashlib.sha256(data).hexdigest().upper() != h:
            raise ValueError("Review this changed Scene Look dependency before running it.")
        scripts.append(data.decode("utf8"))
    files = []
    for i in range(24):
        path = source / f"phase-{i:02d}.png"
        if path.stat().st_size > 512 * 1024:
            raise ValueError("Expected a small frame.")
        data = path.read_bytes()
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            if image.size != (160, 160) or image.mode != "RGBA" or image.n_frames != 1:
                raise ValueError("Provide 24 single 160 × 160 RGBA frames from Blender.")
            image.verify()
        files.append(base64.b64encode(data).decode("ascii"))
    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="cinder-grade-"))
        pw = stack.enter_context(sync_playwright())
        context = pw.chromium.launch_persistent_context(
            tmp,
            channel="chrome",
            headless=True,
            chromium_sandbox=True,
            offline=True,
            timeout=12000,
            service_workers="block",
            permissions=[],
            accept_downloads=False,
            args=[
                "--disable-background-networking",
                "--disable-extensions",
                "--disable-component-update",
                "--disable-sync",
                "--no-first-run",
            ],
        )
        stack.callback(context.close)
        context.route("**/*", lambda route: route.abort())
        page = context.pages[0]
        page.set_content("<!doctype html><title>Orrery frames</title>")
        for script in scripts:
            page.add_script_tag(content=script)
        setup = page.evaluate(
            """async ([frames,settings])=>{
        const make=(w,h)=>Object.assign(document.createElement('canvas'),{width:w,height:h})
        const src=make(160,160),dst=make(160,160),atlas=make(6*160,4*160);
        const originals=await Promise.all(frames.map(async data=>{let img=new Image();img.src="data:image/png;base64,"+data;await img.decode();return img}))
        const engine=RuntimeSceneLookRenderer.create()
        const plan=RuntimeSceneLook.composePlan(settings)
        if(plan.status!=='ready')throw Error('invalid plan')
        const ctx=src.getContext('2d',{willReadFrequently:true}),dc=dst.getContext('2d',{willReadFrequently:true})
        const at=atlas.getContext('2d')
        let changed=0, alpha=0, count=0
        const sample=(i,verify=false)=>{
          i=i%24;const t=performance.now()
          ctx.clearRect(0,0,160,160);ctx.drawImage(originals[i],0,0);
          const result=engine.render(src,dst,plan)
          if(result.last.outcome!=='webgl2')throw Error(result.last.reason)
          const px=dc.getImageData(0,0,160,160).data
          if(verify){
           const source=ctx.getImageData(0,0,160,160).data
           for(let j=0;j<px.length;j+=4){count++;if(px[j+3]!=source[j+3])alpha++;if(px[j]!=source[j]||px[j+1]!=source[j+1]||px[j+2]!=source[j+2])changed++}
           at.drawImage(dst,i%6*160,Math.floor(i/6)*160)
          }
          return performance.now()-t
        }
        const stats=()=>({changed,alpha,count,report:engine.inspect(),sheet:atlas.toDataURL().split(',')[1],ended:engine.dispose().state})
        for(let i=0;i<24;i++)sample(i,true);
        return stats();
    }""",
            [files, settings],
        )

    sheet = base64.b64decode(setup.pop("sheet"), validate=True)
    if setup["alpha"] or setup["ended"] != "disposed" or setup["report"]["metrics"]["frames"] != 24:
        raise ValueError("The WebGL2 pass did not preserve the complete mask.")
    with target.open("xb") as f:
        f.write(sheet)
    print(
        json.dumps(
            dict(
                frames=24,
                sha256=hashlib.sha256(sheet).hexdigest(),
                alpha_changes=setup["alpha"],
                changed=setup["changed"],
            )
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("agb", type=Path)
    p.add_argument("frames", type=Path)
    p.add_argument("target", type=Path)
    p.add_argument("--tint", default="#bcfaff")
    p.add_argument("--strength", type=float, default=0.18)
    opts = p.parse_args()
    grade(opts.agb, opts.frames, opts.target, opts.tint, opts.strength)
