// Presentation geometry only. A bounded native stage leaves evidence visible.
// The default viewport budget is independent of controller/record contents.
// Explicit user layout/height and reading/fullscreen always retain ownership.
// Natural flow is safer than fitting a multi-row strip as one image row.
// Use the horizontal band's stable CSS bounds (130px, 10px gap, 8px insets),
// never a previous fitted row count. Cameras always stay below the viewer.
export function cameraBandNeedsNaturalFlow({cameraCount=0,sceneWidth=0,cameraVisible=false}={}) {
  return cameraVisible&&cameraCount>1&&(cameraCount>3||sceneWidth<16+cameraCount*130+(cameraCount-1)*10);
}

export function fitWorkbenchFrame({available, sceneWidth, aspect, sceneOverhead, dockHeight, windowHeight, consoleMinHeight=480, sceneMinimumHeight=0, autoContent=false, cameraHeight=0, consoleFitHeight=0, cameraCount=0}) {
  const values=[available,sceneWidth,aspect,sceneOverhead,dockHeight,windowHeight,consoleMinHeight,sceneMinimumHeight,cameraHeight,consoleFitHeight,cameraCount];
  if(values.some(value=>!Number.isFinite(value))||available<=0||sceneWidth<=0||aspect<=0||windowHeight<700)return null;
  if(cameraBandNeedsNaturalFlow({cameraCount,sceneWidth,cameraVisible:cameraHeight>0}))return null;
  const dockGap=12;
  const imageSpace=sceneWidth;
  if(imageSpace<=0)return null;
  // Default evidence shares ONE viewport-derived budget with both native
  // observation regions. Explicit heights, short screens and custom layouts
  // keep their existing natural overflow; no user preference is rewritten.
  if(autoContent&&windowHeight>=850){
    const fixed=Math.max(0,sceneOverhead-cameraHeight),cameraMin=cameraHeight>0?96:0;
    const usable=Math.floor(available-dockGap-1); // fractional border rounding
    const workspaceMin=Math.ceil(Math.max(consoleFitHeight,fixed+180+cameraMin,sceneMinimumHeight));
    const maxDock=usable-workspaceMin;
    if(maxDock>=200){
      const dockHeight=Math.min(maxDock,Math.max(200,Math.min(270,Math.round(windowHeight*.24+16))));
      const preferredCamera=cameraHeight>0?Math.max(120,Math.min(170,windowHeight*.16)):0;
      const height=Math.min(usable-dockHeight,Math.ceil(Math.max(consoleFitHeight,fixed+preferredCamera+sceneWidth/aspect))),dynamic=height-fixed;
      // Use the normal camera preference, not the previous fitted height:
      // repeated ResizeObserver passes and reading/restore are idempotent.
      const camera=cameraHeight>0?Math.min(preferredCamera,Math.max(cameraMin,Math.floor(dynamic/3))):0;
      const imageHeight=Math.min(sceneWidth/aspect,dynamic-camera);
      return {height,imageHeight,imageWidth:imageHeight*aspect,cameraHeight:camera,dockHeight,
        fitContent:true,dockMax:Math.max(360,Math.floor(windowHeight*.6)),dockGap};
    }
  }
  // Natural overflow is preferable to clipping task/errors/stops on short screens.
  // The image keeps its exact aspect inside the stage, with neutral letterboxing.
  const budget=Math.max(0,available-dockHeight-dockGap);
  const imageHeight=Math.min(imageSpace/aspect,Math.max(240,budget-sceneOverhead));
  const imageWidth=imageHeight*aspect;
  const height=Math.ceil(Math.max(consoleMinHeight,imageHeight+sceneOverhead,sceneMinimumHeight));
  return {height,imageHeight,imageWidth,dockMax:Math.max(360,Math.floor(windowHeight*.6)),dockGap};
}
