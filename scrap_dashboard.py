#!/usr/bin/env python3
"""Serve Mad Max's live map, fixed scrap itinerary, POIs and Legend progress."""
import argparse
import json
import math
import mimetypes
import os
import secrets
import threading
import time
from functools import lru_cache
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from scrap_route import economy_data, plan_route
from live_position import LivePosition
from road_navigation import RoadNetwork
from native_waypoint import NativeWaypoint
from map_pois import MapPOIs
from legend_progress import LegendProgress
from live_map_visibility import LiveMapVisibility

ASSET_ROOT = Path(__file__).with_name("web_assets").resolve()
MAP_BOUNDS = {"min_x": -16384.0, "max_x": 16384.0, "min_z": -16384.0, "max_z": 16384.0}
SKIP_FILE = Path(__file__).with_name("skipped-waypoints.json")
PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Mad Max · Wasteland Map</title>
<style>
:root{color-scheme:dark;font:14px system-ui,sans-serif;background:#191611;color:#f1e7d5;--panel:#211d17;--muted:#b7aa91;--border:#514534;--accent:#eea54a}
*{box-sizing:border-box}body{margin:0;overflow:hidden}button,input,select{font:inherit}button{cursor:pointer;touch-action:manipulation}button,select,input{border:1px solid var(--border);border-radius:5px;background:#31291f;color:inherit;padding:.6rem .7rem}button:hover{background:#483923}button:disabled{opacity:.45;cursor:default}input,select{width:100%;min-width:0}button.primary{background:var(--accent);border-color:var(--accent);color:#211708;font-weight:750}.muted{color:var(--muted)}small{font-size:.77rem}h2{font-size:1rem;margin:0}p{margin:.5rem 0}header{height:50px;display:flex;align-items:center;gap:12px;padding:0 12px;border-bottom:1px solid var(--border);background:#191611;position:relative;z-index:20}header strong{letter-spacing:.07em;font-size:.95rem}header #status{margin-left:auto;font-size:.75rem;color:var(--muted)}#menuToggle{padding:.35rem .65rem;font-size:1rem}#layout{height:calc(100dvh - 50px);display:flex}aside{width:320px;flex-shrink:0;background:var(--panel);border-right:1px solid var(--border);display:flex;flex-direction:column;z-index:15;overflow:hidden}body.sidebar-closed aside{display:none}.side-top{padding:14px;border-bottom:1px solid var(--border)}.side-top h2{margin-bottom:10px}.route-picker{display:grid;grid-template-columns:1fr;gap:8px}.route-note{font-size:.75rem;line-height:1.5;color:var(--muted);margin:9px 0 0}.tabs{display:flex;padding:10px 12px 0;gap:6px}.tabs button{flex:1;background:transparent}.tabs button[aria-selected=true]{border-color:var(--accent);color:var(--accent)}.pane{overflow:auto;flex:1;padding:12px;scrollbar-color:#776042 #211d17}.pane[hidden]{display:none}.pane-tools{display:flex;gap:6px;margin:9px 0}.pane-tools button{flex:1;font-size:.78rem;padding:.45rem}.type-row{display:flex;gap:8px;align-items:center;padding:6px 0;min-height:36px;border-bottom:1px solid #ffffff08;cursor:pointer}.type-row input{width:17px;height:17px;flex-shrink:0;accent-color:var(--accent)}.type-icon{width:26px;height:26px;object-fit:contain;filter:drop-shadow(0 1px 2px #000);flex-shrink:0}.generic-icon{width:26px;text-align:center;color:#e5c494;font-size:20px}.type-name{flex:1;font-size:.83rem}.type-count{color:var(--muted);font-size:.76rem}.layer-note{font-size:.74rem;line-height:1.5;color:var(--muted);margin:12px 0}.legend-filters{display:grid;gap:7px;margin:8px 0}.challenge{padding:12px 0;border-bottom:1px solid var(--border)}.challenge strong{font-size:.88rem}.challenge p{font-size:.78rem;line-height:1.45;color:var(--muted)}.challenge-meta{display:flex;justify-content:space-between;gap:8px;font-size:.74rem;margin:6px 0}.challenge progress{width:100%;height:7px;accent-color:var(--accent)}#mapViewport{position:relative;overflow:hidden;flex:1;min-width:0;background:#bda77a;touch-action:none}.map-stage{position:absolute;left:0;top:0;transform-origin:0 0;background:url('/assets/map/map_terrain.png') center/100% 100% no-repeat;will-change:transform}.roads-layer,.route-layer,.marker-layer{position:absolute;inset:0;pointer-events:none}.roads-layer{z-index:1}.roads-layer svg,.route-layer{display:block;width:100%;height:100%;shape-rendering:geometricPrecision}.route-layer{z-index:2}.route-path{fill:none;stroke:#ff00ff;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke;filter:drop-shadow(0 1px 1px #35183e);opacity:.9}.route-access{stroke-dasharray:3 4;stroke-width:1.25;opacity:.8}.marker-layer{z-index:3}.poi-icon,.scrap-dot,.generic-dot{position:absolute;transform:translate(-50%,-50%)}.poi-icon{width:24px;height:24px;object-fit:contain;filter:drop-shadow(0 1px 2px #000)}.generic-dot{width:9px;height:9px;background:#8dd1ea;border:1px solid #102c37;rotate:45deg}.scrap-dot{width:6px;height:6px;border:1px solid #fff3d4;border-radius:50%;background:#67411e;box-shadow:0 0 2px #000}.pin,.player-pin{position:absolute;transform:translate(-50%,-50%);z-index:5}.pin{width:25px;height:25px;border:3px solid white;border-radius:50%;background:#ed8e24;box-shadow:0 0 0 4px #52240088}.pin:after{content:'';position:absolute;inset:5px;border-radius:50%;background:#562e0c}.player-pin{width:16px;height:16px;border:2px solid white;border-radius:50%;background:#52e642;box-shadow:0 0 0 3px #123f1588;z-index:6}.player-pin[data-heading]:before{content:'';position:absolute;left:50%;top:50%;width:19px;height:29px;background:#52e642;clip-path:polygon(50% 0,100% 100%,50% 78%,0 100%);transform:translate(-50%,-100%) rotate(var(--heading));transform-origin:50% 100%;filter:drop-shadow(0 0 2px #000)}.zoom-controls{position:absolute;z-index:7;right:12px;top:12px;display:grid;gap:5px}.zoom-controls button{width:38px;height:38px;background:#211d17ed;font-size:20px;padding:0;box-shadow:0 2px 6px #0005}.zoom-controls button.small{font-size:10px;font-weight:700}.map-key{position:absolute;left:12px;top:12px;z-index:6;background:#211d17e8;padding:6px 8px;border-radius:5px;font-size:.7rem;max-width:calc(100% - 75px);pointer-events:none}.map-key span{white-space:nowrap;margin-right:8px}.key-player{color:#69ed59}.key-goal{color:#ffa33b}.key-route{color:#ff52ff}.destination{position:absolute;z-index:8;bottom:12px;left:50%;transform:translateX(-50%);width:min(520px,calc(100% - 24px));border:1px solid #746044;border-radius:8px;background:#211d17f5;box-shadow:0 3px 20px #0006;touch-action:auto}.destination-main{padding:10px 12px}.destination-heading{display:flex;align-items:center;justify-content:space-between;gap:10px}.destination-heading strong{font-size:1.05rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#leg{color:var(--accent);white-space:nowrap;font-weight:700}#routeStatus,#nativeStatus{font-size:.74rem;color:var(--muted);line-height:1.4;margin-top:4px}#error{font-size:.78rem;color:#ffb5a7;line-height:1.4;margin-top:4px}#error:empty{display:none}.destination details{font-size:.72rem;color:var(--muted);margin-top:5px}.destination summary{cursor:pointer}#waypointUuid{display:block;overflow-wrap:anywhere;font-size:.69rem;margin-top:3px}.actions{display:grid;grid-template-columns:1fr 1.15fr 1fr;border-top:1px solid var(--border)}.actions button{border:0;border-right:1px solid var(--border);border-radius:0;padding:13px 3px;font-size:.77rem;font-weight:800;letter-spacing:.025em;background:transparent}.actions button:last-child{border-right:0}.actions #next{color:var(--accent)}.actions #setGame{color:#dbe5b8}.destination-summary{color:var(--muted);font-size:.72rem;padding:5px 12px 7px;border-top:1px solid #ffffff0b}#backdrop{display:none}
.zoom-controls button[aria-pressed=true]{background:var(--accent);color:#211708;border-color:#ffe0a2}.follow-setting{font-size:.8rem;margin-top:8px}.map-loading .map-stage,.map-loading .roads-layer,.map-loading .route-layer,.map-loading .marker-layer{visibility:hidden}.map-loading:after{content:'Loading map…';position:absolute;inset:30% 0 auto;text-align:center;color:#392d1e;pointer-events:none}
.roads-layer svg,.route-layer{overflow:visible}
.zoom-controls{justify-items:end}.zoom-controls button.small{width:max-content;min-width:38px;padding-inline:6px}
.destination-heading strong{flex:1;min-width:0}button.destination-heading{width:100%;border:0;background:transparent;padding:0;min-height:28px;text-align:left}.destination-chevron{width:16px;flex-shrink:0;text-align:center;font-size:12px}#toggleDestination[aria-expanded=true] .destination-chevron{transform:rotate(180deg)}.destination-collapsed #destinationDetails,.destination-collapsed .destination-summary{display:none}.destination-collapsed .destination-main{padding:5px 10px}
@media(max-width:700px),(max-height:600px){header strong{font-size:.85rem}header #status{max-width:42%;text-align:right;font-size:.68rem}aside{position:absolute;top:50px;bottom:0;left:0;width:min(330px,88vw);box-shadow:10px 0 30px #0007}body:not(.sidebar-closed) #backdrop{display:block;position:fixed;inset:50px 0 0;z-index:12;background:#0007;border:0;border-radius:0}body.sidebar-closed aside{display:none}.destination{bottom:max(8px,env(safe-area-inset-bottom));width:calc(100% - 16px)}.destination-main{padding:8px 10px}.destination-heading strong{font-size:.94rem}.map-key{left:8px;top:8px;font-size:.65rem;max-width:calc(100% - 62px)}.zoom-controls{right:8px;top:8px}.actions button{padding:14px 2px}.route-note{font-size:.72rem}}
@media(orientation:landscape) and (max-height:600px){.destination{width:min(520px,calc(100% - 16px))}.destination-main{max-height:calc(100dvh - 130px);overflow-y:auto}.actions button{padding:10px 2px;min-height:44px}aside{overflow:auto}.pane{overflow:visible;flex:none}.side-top{flex-shrink:0;padding:10px 12px}.route-picker{grid-template-columns:minmax(0,1fr) auto}}
</style></head><body>
<script>(()=>{if(matchMedia('(max-width:700px), (max-height:600px)').matches)document.body.classList.add('sidebar-closed');let compact=matchMedia('(orientation:landscape) and (max-height:600px)').matches;try{const saved=localStorage.getItem('madmax-compact-destination-v1');if(saved==='true'||saved==='false')compact=saved==='true'}catch{}document.body.classList.toggle('destination-collapsed',compact)})();</script>
<header><button id="menuToggle" aria-label="Map menu" aria-expanded="true">☰</button><strong>MAD MAX / WASTELAND</strong><span id="status">Connecting…</span></header>
<button id="backdrop" aria-label="Close menu"></button>
<div id="layout"><aside id="sidebar" aria-label="Map settings">
<section class="side-top"><h2>Plan route</h2><div class="route-picker"><select id="routeMode" aria-label="Route type"><option value="scrap">Scrap round</option><option value="scavenging">Scavenging round</option><option value="destination">Custom destination</option></select><button id="optimize" class="primary">Optimize route</button></div><p id="routeNote" class="route-note">The order stays fixed after collecting. Only this button reoptimizes it using the road network.</p><label class="type-row follow-setting"><input id="followPlayer" type="checkbox"><span>Minimap mode · heading up</span></label></section>
<div class="tabs" role="tablist"><button id="layersTab" role="tab" aria-selected="true" aria-controls="layersPane">Map & key</button><button id="legendsTab" role="tab" aria-selected="false" aria-controls="legendsPane">Legend</button></div>
<section id="layersPane" class="pane" role="tabpanel"><label class="type-row"><input id="onlyVisibleInGame" type="checkbox"><span>Only visible in game</span></label><p id="visibilityStatus" class="layer-note">Loading active scavenging locations from the game…</p><input id="poiSearch" type="search" placeholder="Search name or type…" aria-label="Search map points"><div class="pane-tools"><button id="showAll">Show all</button><button id="hideAll">Hide all</button></div><div id="layerList">Loading map icons…</div><p id="coverageNote" class="layer-note"></p><p class="layer-note">Scavenging markers show only active locations from the game. Discovery/completion status is unknown for other POIs. Extra location layers are unfiltered source data, may overlap map icons and are off by default. Filters do not change your scrap route.</p></section>
<section id="legendsPane" class="pane" role="tabpanel" hidden><input id="legendSearch" type="search" placeholder="Search Legend challenges…" aria-label="Search Legend challenges"><div class="legend-filters"><select id="legendState" aria-label="Challenge status"><option value="active">Active challenges</option><option value="all">All challenges</option><option value="completed">Completed</option><option value="hidden">Locked</option><option value="unknown">Progress unknown</option></select><select id="legendCategory" aria-label="Challenge category"><option value="">All categories</option></select></div><p id="legendSummary" class="layer-note">Loading progress…</p><div id="challengeList"></div></section>
</aside><main id="mapViewport" class="map-loading" aria-label="Interactive Wasteland map"><div id="mapStage" class="map-stage"></div><div id="roadsLayer" class="roads-layer"></div><svg id="routeLayer" class="route-layer" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><polyline id="routePath" class="route-path"></polyline><polyline id="accessStart" class="route-path route-access"></polyline><polyline id="accessEnd" class="route-path route-access"></polyline></svg><div id="markerLayer" class="marker-layer"><i id="player" class="player-pin" hidden></i><i id="pin" class="pin" hidden></i></div>
<div class="map-key"><span class="key-player">▲ Heading</span><span class="key-goal">● Destination</span><span class="key-route">━ Road route</span></div>
<div class="zoom-controls"><button id="zoomIn" aria-label="Zoom in">+</button><button id="zoomOut" aria-label="Zoom out">−</button><button id="centerPlayer" class="small" aria-label="Follow player" aria-pressed="false">FOLLOW</button><button id="zoomReset" class="small" aria-label="Whole map">MAP</button></div>
<section class="destination" aria-label="Selected destination"><div class="destination-main"><button id="toggleDestination" class="destination-heading" aria-controls="destinationDetails" aria-expanded="false" aria-label="Show destination details"><strong id="order">Loading destination…</strong><span id="leg">—</span><span class="destination-chevron" aria-hidden="true">▴</span></button><div id="destinationDetails"><div id="routeStatus" role="status">Waiting for live position</div><div id="nativeStatus" role="status">Checking GPS mod…</div><details><summary>Location details</summary><div id="description"></div><div id="coords"></div><code id="waypointUuid"></code></details></div><div id="error" role="alert"></div></div><div class="actions"><button id="back" disabled>UNDO SKIP</button><button id="next" disabled>SKIP</button><button id="setGame" disabled>IN GAME</button></div><div class="destination-summary"><span id="remaining">—</span> <span id="remainingLabel">scrap remaining</span> · <span id="skipped">0</span> skipped · save <span id="saved">—</span></div></section>
</main></div>
<script>
const $=id=>document.getElementById(id),number=n=>Number(n).toLocaleString('en-GB',{maximumFractionDigits:1});
const viewport=$('mapViewport'),stage=$('mapStage'),roadsLayer=$('roadsLayer'),routeLayer=$('routeLayer'),markerLayer=$('markerLayer');
const csrfToken='__WAYPOINT_TOKEN__',MAX_ZOOM=16,view={scale:1,x:0,y:0,pointers:new Map()};
let state=null,cursor=0,mode='scrap',selectedPoint=null,catalog=null,types=new Map(),visiblePoints=[],layerPrefs={};
let scavengingState=null,scavengingCursor=0,scavengingPending=false,scavengingError='';
let roadSvg=null,baseSize=1,mapWidth=0,mapHeight=0,gesture=null,tapStart=null,centered=false,livePosition=null,liveReceivedAt=0;
let navigationUuid=null,navigationOrigin=null,navigationPending=false,lastNavigationAt=0;
let nativeReady=false,nativePid=null,nativePending=false,nativeAttemptUuid=null,gameSyncEnabled=false;
let optimizing=false,routeBusy=false,routeEpoch=0,legends=null,lastLegendSave=null,legendPending=false;
let following=false,positionSampled=false,restoredZoom=false,restoredCenter=null,mapRotation=0,mapCos=1,mapSin=0;
let headingFrame=0,headingFrameAt=0,headingTarget=null,headingSampleAt=0;
let onlyVisibleInGame=false,gameVisibleIds=new Set(),gameScavengingIds=new Set(),visibilityRevision=null,visibilityPending=false;
try{const saved=localStorage.getItem('madmax-route-kind-v1');if(saved==='scrap'||saved==='scavenging')mode=saved}catch{}
try{const saved=JSON.parse(localStorage.getItem('madmax-layers-v1')||'{}');if(saved&&typeof saved==='object'&&!Array.isArray(saved))layerPrefs=saved}catch{}
try{const saved=JSON.parse(localStorage.getItem('madmax-navigation-view-v1')||'null');if(saved){following=saved.follow===true;if(Number.isFinite(saved.zoom)&&saved.zoom>=1&&saved.zoom<=MAX_ZOOM){view.scale=saved.zoom;restoredZoom=true}if(Number.isFinite(saved.rotation)&&Math.abs(saved.rotation)<=360)setMapRotation(saved.rotation);if(saved.center&&Number.isFinite(saved.center.x)&&Number.isFinite(saved.center.y)&&saved.center.x>=0&&saved.center.x<=1&&saved.center.y>=0&&saved.center.y<=1)restoredCenter=saved.center}}catch{}
function saveNavigationView(){if(baseSize<=1)return;const middle=unrotatePoint({x:viewport.clientWidth/2,y:viewport.clientHeight/2}),center={x:(middle.x-view.x)/(baseSize*view.scale),y:(middle.y-view.y)/(baseSize*view.scale)};try{localStorage.setItem('madmax-navigation-view-v1',JSON.stringify({follow:following,zoom:view.scale,center,rotation:mapRotation}))}catch{}}
function updateFollowControl(){$('followPlayer').checked=following;$('centerPlayer').setAttribute('aria-pressed',String(following))}
function setFollowing(enabled){following=enabled;updateFollowControl();if(headingFrame)cancelAnimationFrame(headingFrame);headingFrame=0;if(enabled&&liveFresh()){centerOn(livePosition,centered||restoredZoom?view.scale:4);startHeadingAnimation();viewport.classList.remove('map-loading')}else positionMarkers();saveNavigationView()}
$('followPlayer').onchange=event=>setFollowing(event.target.checked);updateFollowControl();
try{onlyVisibleInGame=localStorage.getItem('madmax-only-visible-in-game-v1')==='true'}catch{}
$('onlyVisibleInGame').checked=onlyVisibleInGame;
$('onlyVisibleInGame').onchange=event=>{onlyVisibleInGame=event.target.checked;try{localStorage.setItem('madmax-only-visible-in-game-v1',String(onlyVisibleInGame))}catch{}renderLayers();renderMarkers();updateVisibility()};
function allowedByGameVisibility(point,type){if(type.id==='62')return gameScavengingIds.has(point.source_id);return !onlyVisibleInGame||type.visibility_exempt===true||point.source==='mapicons'&&gameVisibleIds.has(point.source_id)}
async function updateVisibility(){if(visibilityPending)return;visibilityPending=true;try{const response=await fetch('/api/map-visibility',{cache:'no-store',signal:AbortSignal.timeout(3000)}),data=await response.json();if(!response.ok)throw Error(data.error||'Current visibility unavailable');const revision=data.revision+':'+data.scavenging_revision;if(revision!==visibilityRevision){visibilityRevision=revision;gameVisibleIds=new Set(data.visible_ids);gameScavengingIds=new Set(data.scavenging_ids);renderLayers();renderMarkers()}$('visibilityStatus').textContent='Scavenging: '+data.scavenging_ids.length+' active locations. '+(onlyVisibleInGame?'Other map icons match the game map; pickups and extra scavenging layers follow their layer settings.':'Other markers follow their layer settings.')}catch(error){const hadState=visibilityRevision!==null;visibilityRevision=null;gameVisibleIds.clear();gameScavengingIds.clear();if(hadState){renderLayers();renderMarkers()}$('visibilityStatus').textContent=error.message+' · Scavenging markers are waiting for a connection to the game.'}finally{visibilityPending=false}}
function clamp(value,min,max){return Math.max(min,Math.min(max,value))}
function setMapRotation(angle){angle=((angle+180)%360+360)%360-180;if(angle===mapRotation)return false;mapRotation=angle;const radians=angle*Math.PI/180;mapCos=Math.cos(radians);mapSin=Math.sin(radians);return true}
function headingDelta(target,current){return((target-current)%360+540)%360-180}
function updateHeadingTarget(heading,now=performance.now()){if(!Number.isFinite(heading))return;const target=-heading,elapsed=headingSampleAt?now-headingSampleAt:1000;headingSampleAt=now;if(!Number.isFinite(headingTarget)||elapsed>2000){headingTarget=target;return}headingTarget+=headingDelta(target,headingTarget)*(1-Math.exp(-Math.min(1000,Math.max(0,elapsed))/350))}
function startHeadingAnimation(){if(headingFrame||!following||!liveFresh()||view.pointers.size||!Number.isFinite(livePosition.heading)||!Number.isFinite(headingTarget))return;headingFrameAt=performance.now();headingFrame=requestAnimationFrame(animateHeading)}
function animateHeading(now){headingFrame=0;if(!following||!liveFresh()||view.pointers.size||!Number.isFinite(livePosition.heading)||!Number.isFinite(headingTarget))return;const delta=headingDelta(headingTarget,mapRotation),settled=Math.abs(delta)<.03,elapsed=Math.min(64,Math.max(0,now-headingFrameAt));headingFrameAt=now;if(setMapRotation(settled?headingTarget:mapRotation+delta*(1-Math.exp(-elapsed/220))))applyView();if(!settled)headingFrame=requestAnimationFrame(animateHeading)}
function unrotatePoint(p,width=viewport.clientWidth,height=viewport.clientHeight){const ax=width/2,ay=height*.43,dx=p.x-ax,dy=p.y-ay;return{x:ax+mapCos*dx+mapSin*dy,y:ay-mapSin*dx+mapCos*dy}}
function mapPosition(p){const b=state?.bounds||{min_x:-16384,max_x:16384,min_z:-16384,max_z:16384};return{left:100*(p.x-b.min_x)/(b.max_x-b.min_x),top:100*(p.z-b.min_z)/(b.max_z-b.min_z)}}
function screenPosition(p){const ax=viewport.clientWidth/2,ay=viewport.clientHeight*.43,dx=p.left*baseSize*view.scale/100+view.x-ax,dy=p.top*baseSize*view.scale/100+view.y-ay;return{x:ax+mapCos*dx-mapSin*dy,y:ay+mapSin*dx+mapCos*dy}}
function placeMarker(marker,position){marker.dataset.mapLeft=position.left;marker.dataset.mapTop=position.top;positionMarker(marker)}
function positionMarker(marker){const p=screenPosition({left:Number(marker.dataset.mapLeft),top:Number(marker.dataset.mapTop)}),outside=p.x< -35||p.y< -35||p.x>viewport.clientWidth+35||p.y>viewport.clientHeight+35;marker.hidden=outside;if(!outside){marker.style.left=p.x+'px';marker.style.top=p.y+'px'}}
function positionMarkers(){for(const marker of markerLayer.querySelectorAll('[data-map-left]'))positionMarker(marker);if(!currentDestination())$('pin').hidden=true;if(!liveFresh())$('player').hidden=true;else if(Number.isFinite(livePosition.heading))$('player').style.setProperty('--heading',(following?0:livePosition.heading+mapRotation)+'deg')}
function updateVectorView(vector){if(vector)vector.setAttribute('viewBox',`${-view.x*100/(baseSize*view.scale)} ${-view.y*100/(baseSize*view.scale)} ${viewport.clientWidth*100/(baseSize*view.scale)} ${viewport.clientHeight*100/(baseSize*view.scale)}`)}
function applyView(){const width=viewport.clientWidth,height=viewport.clientHeight,ax=width/2,ay=height*.43;if(!following){const middle=unrotatePoint({x:width/2,y:height/2}),halfX=(Math.abs(mapCos)*width+Math.abs(mapSin)*height)/2,halfY=(Math.abs(mapSin)*width+Math.abs(mapCos)*height)/2,size=baseSize*view.scale;view.x=size>=2*halfX?clamp(view.x,middle.x+halfX-size,middle.x-halfX):middle.x-size/2;view.y=size>=2*halfY?clamp(view.y,middle.y+halfY-size,middle.y-halfY):middle.y-size/2}stage.style.transform=`translate(${ax}px,${ay}px) rotate(${mapRotation}deg) translate(${-ax}px,${-ay}px) translate3d(${view.x}px,${view.y}px,0) scale(${view.scale})`;for(const layer of [roadsLayer,routeLayer]){layer.style.transformOrigin=`${ax}px ${ay}px`;layer.style.transform=`rotate(${mapRotation}deg)`}updateVectorView(roadSvg);updateVectorView(routeLayer);positionMarkers()}
function resizeMap(){const old=baseSize,next=Math.max(viewport.clientWidth,viewport.clientHeight),oldMiddle=unrotatePoint({x:mapWidth/2,y:mapHeight/2},mapWidth,mapHeight),cx=(oldMiddle.x-view.x)/(old*view.scale),cy=(oldMiddle.y-view.y)/(old*view.scale);baseSize=next;mapWidth=viewport.clientWidth;mapHeight=viewport.clientHeight;stage.style.width=stage.style.height=next+'px';const middle=unrotatePoint({x:mapWidth/2,y:mapHeight/2});if(restoredCenter&&next>1){view.x=middle.x-restoredCenter.x*next*view.scale;view.y=middle.y-restoredCenter.y*next*view.scale;restoredCenter=null;centered=true}else if(old>1){view.x=middle.x-cx*next*view.scale;view.y=middle.y-cy*next*view.scale}applyView()}
new ResizeObserver(resizeMap).observe(viewport);
function zoomAt(scale,x=viewport.clientWidth/2,y=viewport.clientHeight/2){const next=clamp(scale,1,MAX_ZOOM);if(next===view.scale)return;const point=unrotatePoint({x,y}),wx=(point.x-view.x)/view.scale,wy=(point.y-view.y)/view.scale;view.x=point.x-wx*next;view.y=point.y-wy*next;view.scale=next;if(following&&liveFresh()&&!view.pointers.size)centerOn(livePosition);else applyView();saveNavigationView()}
function centerOn(p,scale=view.scale){if(!p)return;const pos=mapPosition(p);view.scale=clamp(scale,1,MAX_ZOOM);view.x=viewport.clientWidth/2-pos.left*baseSize*view.scale/100;view.y=viewport.clientHeight*.43-pos.top*baseSize*view.scale/100;centered=true;applyView()}
function eventPoint(event){const r=viewport.getBoundingClientRect();return{x:event.clientX-r.left,y:event.clientY-r.top}}
function updateGesture(){const points=[...view.pointers.values()];if(!gesture||!points.length)return;if(points.length===1&&gesture.kind==='pan'){const start=unrotatePoint(gesture.point),end=unrotatePoint(points[0]);view.x=gesture.x+end.x-start.x;view.y=gesture.y+end.y-start.y;applyView()}else if(points.length===2&&gesture.kind==='pinch'&&gesture.distance>0){const[a,b]=points,next=clamp(gesture.scale*Math.hypot(b.x-a.x,b.y-a.y)/gesture.distance,1,MAX_ZOOM),start=unrotatePoint({x:gesture.midX,y:gesture.midY}),end=unrotatePoint({x:(a.x+b.x)/2,y:(a.y+b.y)/2});view.x=end.x-(start.x-gesture.x)/gesture.scale*next;view.y=end.y-(start.y-gesture.y)/gesture.scale*next;view.scale=next;applyView()}}
function beginGesture(){const points=[...view.pointers.values()];if(points.length===1)gesture={kind:'pan',point:points[0],x:view.x,y:view.y};else if(points.length===2){const[a,b]=points;gesture={kind:'pinch',distance:Math.hypot(b.x-a.x,b.y-a.y),midX:(a.x+b.x)/2,midY:(a.y+b.y)/2,scale:view.scale,x:view.x,y:view.y}}else gesture=null}
viewport.addEventListener('pointerdown',event=>{if(event.target.closest('button,input,select,.destination'))return;tapStart=view.pointers.size?null:eventPoint(event);view.pointers.set(event.pointerId,eventPoint(event));viewport.setPointerCapture(event.pointerId);beginGesture()});
viewport.addEventListener('pointermove',event=>{if(view.pointers.has(event.pointerId)){const p=eventPoint(event);if(tapStart&&Math.hypot(p.x-tapStart.x,p.y-tapStart.y)>8){tapStart=null;if(following&&view.pointers.size===1)setFollowing(false)}view.pointers.set(event.pointerId,p);updateGesture()}});
function endPointer(event){if(!view.pointers.has(event.pointerId))return;if(event.type==='pointerup'&&tapStart&&state)selectAt(eventPoint(event));tapStart=null;view.pointers.delete(event.pointerId);if(viewport.hasPointerCapture(event.pointerId))viewport.releasePointerCapture(event.pointerId);beginGesture();if(!view.pointers.size){if(following&&liveFresh()){centerOn(livePosition);startHeadingAnimation()}saveNavigationView()}}
viewport.addEventListener('pointerup',endPointer);viewport.addEventListener('pointercancel',endPointer);
viewport.addEventListener('wheel',event=>{if(event.target.closest('.destination'))return;event.preventDefault();const p=eventPoint(event);zoomAt(view.scale*(event.deltaY<0?1.25:.8),p.x,p.y)},{passive:false});
$('zoomIn').onclick=()=>zoomAt(view.scale*1.5);$('zoomOut').onclick=()=>zoomAt(view.scale/1.5);$('zoomReset').onclick=()=>{setFollowing(false);setMapRotation(0);view.scale=1;view.x=viewport.clientWidth/2-baseSize/2;view.y=viewport.clientHeight/2-baseSize/2;centered=true;applyView();saveNavigationView()};$('centerPlayer').onclick=()=>setFollowing(true);
function toggleMenu(open){document.body.classList.toggle('sidebar-closed',!open);$('menuToggle').setAttribute('aria-expanded',String(open))}
const compactLayout=matchMedia('(max-width:700px), (max-height:600px)'),landscapeLayout=matchMedia('(orientation:landscape) and (max-height:600px)');
$('menuToggle').onclick=()=>toggleMenu(document.body.classList.contains('sidebar-closed'));$('backdrop').onclick=()=>toggleMenu(false);toggleMenu(!compactLayout.matches);
let destinationCompactPreference=null;try{const saved=localStorage.getItem('madmax-compact-destination-v1');if(saved==='true'||saved==='false')destinationCompactPreference=saved==='true'}catch{}
function setDestinationCompact(compact){document.body.classList.toggle('destination-collapsed',compact);$('destinationDetails').hidden=compact;$('toggleDestination').setAttribute('aria-expanded',String(!compact));$('toggleDestination').setAttribute('aria-label',compact?'Show destination details':'Hide destination details')}
$('toggleDestination').onclick=()=>{destinationCompactPreference=!document.body.classList.contains('destination-collapsed');setDestinationCompact(destinationCompactPreference);try{localStorage.setItem('madmax-compact-destination-v1',String(destinationCompactPreference))}catch{}};
landscapeLayout.addEventListener('change',()=>{if(destinationCompactPreference===null)setDestinationCompact(landscapeLayout.matches)});setDestinationCompact(destinationCompactPreference??landscapeLayout.matches);
function selectTab(name){for(const tab of ['layers','legends']){$(tab+'Pane').hidden=tab!==name;$(tab+'Tab').setAttribute('aria-selected',String(tab===name))}if(name==='legends')loadLegends()}
$('layersTab').onclick=()=>selectTab('layers');$('legendsTab').onclick=()=>selectTab('legends');
function typeEnabled(type){return typeof layerPrefs[type.id]==='boolean'?layerPrefs[type.id]:type.source!=='location_info'}
function saveLayers(){try{localStorage.setItem('madmax-layers-v1',JSON.stringify(layerPrefs))}catch{}}
function layerTypes(){return[{id:'pickups',label:'Scrap pickups (uncollected)',source:'save',count:state?.remaining||0,visibility_exempt:true},...(catalog?.types||[])]}
function renderLayers(){const list=$('layerList'),query=$('poiSearch').value.toLocaleLowerCase(),counts=new Map();for(const p of catalog?.points||[]){const type=types.get(p.type);if(type&&allowedByGameVisibility(p,type))counts.set(p.type,(counts.get(p.type)||0)+1)}list.replaceChildren();for(const type of layerTypes()){if(query&&!type.label.toLocaleLowerCase().includes(query)&&!catalog?.points.some(p=>p.type===type.id&&p.name.toLocaleLowerCase().includes(query)))continue;const row=document.createElement('label');row.className='type-row';const check=document.createElement('input');check.type='checkbox';check.checked=typeEnabled(type);check.disabled=type.source!=='save'&&!type.count;check.setAttribute('aria-label',type.label);check.onchange=()=>{layerPrefs[type.id]=check.checked;saveLayers();renderMarkers()};row.append(check);if(type.icon){const icon=document.createElement('img');icon.src=type.icon;icon.className='type-icon';icon.alt='';row.append(icon)}else{const icon=document.createElement('span');icon.className='generic-icon';icon.textContent=type.id==='pickups'?'•':'◇';row.append(icon)}const name=document.createElement('span');name.className='type-name';name.textContent=(type.source==='location_info'?'Extra · ':'')+type.label;const count=document.createElement('span');count.className='type-count';count.textContent=type.id==='62'||onlyVisibleInGame&&!type.visibility_exempt?(visibilityRevision!==null&&type.source==='mapicons'?(counts.get(type.id)||0):'?')+' / '+type.count:String(type.count);if(type.excluded_count)row.title=type.excluded_count+' dynamic/template positions not shown as current locations';row.append(name,count);list.append(row)}}
function renderMarkers(){markerLayer.querySelector('.poi-points')?.remove();const layer=document.createElement('div');layer.className='poi-points';const fragment=document.createDocumentFragment(),query=$('poiSearch').value.toLocaleLowerCase();visiblePoints=[];const points=[...(state?.waypoints||[]),...(catalog?.points||[])];for(const p of points){const type=p.type?types.get(p.type):{id:'pickups',label:'Scrap pickups',source:'save',visibility_exempt:true},name=p.name||'Scrap #'+p.order;if(!type||!typeEnabled(type)||!allowedByGameVisibility(p,type)||query&&!(name+' '+type.label).toLocaleLowerCase().includes(query))continue;visiblePoints.push(p);const marker=document.createElement(p.icon?'img':'i');marker.className=p.icon?'poi-icon':p.type?'generic-dot':'scrap-dot';if(p.icon){marker.src=p.icon;marker.alt=''}const pos=mapPosition(p);marker.dataset.mapLeft=pos.left;marker.dataset.mapTop=pos.top;marker.title=name;fragment.append(marker)}layer.append(fragment);markerLayer.prepend(layer);positionMarkers()}
$('poiSearch').oninput=()=>{renderLayers();renderMarkers()};for(const[id,enabled]of[['showAll',true],['hideAll',false]])$(id).onclick=()=>{for(const type of layerTypes())layerPrefs[type.id]=enabled;saveLayers();renderLayers();renderMarkers()};
async function loadPois(){try{const response=await fetch('/api/pois'),data=await response.json();if(!response.ok)throw Error(data.error);catalog=data;types=new Map(data.types.map(type=>[type.id,type]));renderLayers();renderMarkers();$('coverageNote').textContent=data.points.length+' fixed POIs · '+data.types.length+' source types. Dynamic vehicle, patrol, Griffa and save markers are not shown as fixed locations.'}catch(error){$('coverageNote').textContent='POIs unavailable: '+error.message}}
async function loadRoads(){try{const response=await fetch('/assets/map/roads.svg');if(!response.ok)throw Error('Roads unavailable');roadsLayer.innerHTML=await response.text();roadSvg=roadsLayer.querySelector('svg');roadSvg?.setAttribute('preserveAspectRatio','none');updateVectorView(roadSvg)}catch(error){$('error').textContent=error.message}}
function activeRoute(){return mode==='scavenging'?(scavengingError?null:scavengingState):mode==='scrap'?state:null}
function currentDestination(){return mode==='destination'?selectedPoint:activeRoute()?.waypoints[mode==='scavenging'?scavengingCursor:cursor]}
function destinationBody(p){return p.point?{point:p.point}:{uuid:p.uuid}}
function setMode(value){mode=value;$('routeMode').value=value;if(value!=='destination')try{localStorage.setItem('madmax-route-kind-v1',value)}catch{}$('routeNote').textContent=value==='scrap'?'The order stays fixed after collecting. Only this button reoptimizes it using the road network (NN + 2-opt, not a proven exact optimum).':value==='scavenging'?'Loading active scavenging locations from the game…':'Tap a POI or a spot on the map. Optimize route calculates the shortest road route to that destination; your rounds are preserved.';nativeAttemptUuid=null;clearNavigation('Choose a destination…');show();if(value==='scavenging'){updateScavengingRoute();loadLegends()}updateNavigation();if(gameSyncEnabled)syncGameWaypoint()}
$('routeMode').onchange=event=>setMode(event.target.value);
function selectAt(location){if(optimizing||routeBusy)return;let selected=null,nearest=17;for(const p of visiblePoints){const screen=screenPosition(mapPosition(p)),distance=Math.hypot(screen.x-location.x,screen.y-location.y);if(distance<nearest){nearest=distance;selected=p}}if(selected){const index=mode==='scavenging'?activeRoute()?.waypoints.findIndex(p=>p.uuid===selected.uuid):-1;if(index>=0)scavengingCursor=index;else if(selected.type){selectedPoint=selected;mode='destination'}else{cursor=state.waypoints.findIndex(p=>p.uuid===selected.uuid);mode='scrap'}}else if(mode==='destination'){const point=unrotatePoint(location),x=(point.x-view.x)/(baseSize*view.scale)*32768-16384,z=(point.y-view.y)/(baseSize*view.scale)*32768-16384;selectedPoint={uuid:`custom:${x.toFixed(6)}:${z.toFixed(6)}`,name:'Custom map point',type:'custom',x,z,point:{x,z}}}else return;gameSyncEnabled=true;setMode(mode)}
function clearNavigation(message){navigationUuid=null;navigationOrigin=null;for(const id of ['routePath','accessStart','accessEnd'])$(id).setAttribute('points','');$('leg').textContent='—';$('routeStatus').textContent=message}
function drawRoutePoints(id,points){$(id).setAttribute('points',(points||[]).map(p=>{const pos=mapPosition(p);return `${pos.left},${pos.top}`}).join(' '))}
function applyNavigation(data,uuid){navigationUuid=uuid;navigationOrigin=data.origin;drawRoutePoints('routePath',data.points);drawRoutePoints('accessStart',data.access_start);drawRoutePoints('accessEnd',data.access_end);$('leg').textContent=data.status==='ok'?number(data.distance)+' m':'—';$('routeStatus').textContent=data.status==='ok'?'Via roads · '+number(data.access_distance)+' m off-road (dotted)':data.status==='disconnected'?'No connected road route to this destination':'No road route available';if(currentDestination()?.point&&data.destination){selectedPoint={...selectedPoint,...data.destination};$('routeStatus').textContent+=' · height estimated from the nearest road'}}
function liveFresh(){return livePosition&&performance.now()-liveReceivedAt<2000}
function showLivePosition(){if(!state)return;if(!liveFresh()){$('player').hidden=true;$('status').textContent=following?'Follow is waiting for live position':'Live position unavailable';if(navigationUuid)clearNavigation('Road route is waiting for live position');if(positionSampled){if(!centered&&currentDestination())centerOn(currentDestination(),restoredZoom?view.scale:4);viewport.classList.remove('map-loading')}return}const marker=$('player');placeMarker(marker,mapPosition(livePosition));if(Number.isFinite(livePosition.heading)){marker.dataset.heading='';marker.style.setProperty('--heading',(following?0:livePosition.heading+mapRotation)+'deg');marker.hidden=false}if(following&&!view.pointers.size){centerOn(livePosition);startHeadingAnimation()}viewport.classList.remove('map-loading');$('status').textContent=following?'Minimap · heading up':'Minimap · north up';positionMarkers()}
async function updateLivePosition(){try{const response=await fetch('/api/position',{cache:'no-store',signal:AbortSignal.timeout(1500)}),data=await response.json();if(!response.ok)throw Error(data.error);livePosition=data;liveReceivedAt=performance.now();updateHeadingTarget(data.heading,liveReceivedAt)}catch{livePosition=null}positionSampled=true;showLivePosition();setTimeout(updateLivePosition,250)}
async function updateNavigation(){const destination=currentDestination();if(navigationPending||!destination||!liveFresh())return;const now=performance.now();if(navigationUuid===destination.uuid&&(now-lastNavigationAt<2000||navigationOrigin&&Math.hypot(livePosition.x-navigationOrigin.x,livePosition.z-navigationOrigin.z)<10&&now-lastNavigationAt<10000))return;navigationPending=true;lastNavigationAt=now;try{const query=destination.point?new URLSearchParams(destination.point):new URLSearchParams({uuid:destination.uuid}),response=await fetch('/api/navigation?'+query,{cache:'no-store',signal:AbortSignal.timeout(8000)}),data=await response.json();if(!response.ok)throw Error(data.error);if(currentDestination()?.uuid!==destination.uuid||!liveFresh())return;applyNavigation(data,destination.uuid)}catch(error){if(currentDestination()?.uuid===destination.uuid)clearNavigation(error.message)}finally{navigationPending=false}}
function show(){if(!state)return;const round=activeRoute(),p=currentDestination();$('remaining').textContent=mode==='scavenging'?(round?.remaining??'—'):state.remaining;$('remainingLabel').textContent=mode==='scavenging'?'locations in round':'scrap remaining';$('skipped').textContent=mode==='scavenging'?(round?.skipped_count??'—'):state.skipped_count;$('saved').textContent=new Date(state.saved_at).toLocaleTimeString('en-GB');$('optimize').disabled=optimizing||routeBusy||mode==='scavenging'&&!round?.remaining;$('routeMode').disabled=optimizing||routeBusy;$('back').disabled=routeBusy||optimizing||!round?.skipped_count;$('next').disabled=routeBusy||optimizing||!round||!p;$('setGame').disabled=!nativeReady||nativePending||!p;if(mode==='scavenging'){const harvest=legends?.challenges.find(c=>c.rule_id==='OWScavengeCampCleared'&&c.name==='Reaper of the Harvest'),unreachable=round?.optimization?.unreachable?.length||0;$('routeNote').textContent=scavengingError?'Live location status unavailable: '+scavengingError:(harvest?`Legend: ${harvest.current}/${harvest.target} completed. `:'')+(round?round.active_count+' active scavenging locations. ':'Loading locations… ')+'Separate fixed order; reoptimizing changes only this round.'+(unreachable?' Unreachable stops placed last: '+unreachable+'.':'')}if(!p){$('order').textContent=mode==='scrap'?'Scrap round complete':mode==='scavenging'?(round?'No locations in round':'Scavenging round waiting'):'Choose a destination';$('pin').hidden=true;$('coords').textContent='';$('description').textContent=mode==='destination'?'Tap a POI or an empty spot on the map.':'';$('waypointUuid').textContent='';clearNavigation(mode==='destination'?'Tap the map to choose':mode==='scavenging'?(scavengingError||(!round?'Loading live locations…':'No active, unskipped locations')):'No remaining scrap pickups');return}$('order').textContent=mode==='scavenging'?`Scavenging location ${scavengingCursor+1} / ${round.remaining}`:p.name||'Scrap #'+p.order;$('description').textContent=mode==='scavenging'?'Active scavenging location according to the game. The Legend counter shows total completion; inactive markers are not automatically marked as completed.':p.description||(p.type&&p.type!=='custom'?'POI status: discovery/completion unknown':'');$('coords').textContent=`X ${number(p.x)} · ${Number.isFinite(p.y)?'Y '+number(p.y)+' · ':''}Z ${number(p.z)}`;$('waypointUuid').textContent='UUID '+p.uuid;placeMarker($('pin'),mapPosition(p));if(navigationUuid!==p.uuid)clearNavigation('Calculating road route…')}
function applyRoute(route,selectedUuid){const scavenging=route.kind==='scavenging',previous=scavenging?scavengingState:state;if(previous&&selectedUuid&&!route.waypoints.some(p=>p.uuid===selectedUuid)){const previousIndex=previous.waypoints.findIndex(p=>p.uuid===selectedUuid),remaining=new Set(route.waypoints.map(p=>p.uuid));selectedUuid=previous.waypoints.slice(previousIndex+1).find(p=>remaining.has(p.uuid))?.uuid}const selectedIndex=route.waypoints.findIndex(p=>p.uuid===selectedUuid);if(scavenging){scavengingState=route;scavengingCursor=selectedIndex<0?0:selectedIndex;scavengingError=''}else{state=route;cursor=selectedIndex<0?0:selectedIndex}renderLayers();renderMarkers();show();if(gameSyncEnabled)syncGameWaypoint()}
async function post(path,body,timeout=15000){const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Waypoint-Token':csrfToken},body:JSON.stringify(body),signal:AbortSignal.timeout(timeout)}),data=await response.json();if(!response.ok)throw Error(data.error);return data}
async function skipWaypoint(){const round=activeRoute();if(routeBusy||optimizing||!round||!currentDestination())return;const current=currentDestination(),next=round.waypoints[((mode==='scavenging'?scavengingCursor:cursor)+1)%round.waypoints.length],requestedMode=mode;routeBusy=true;routeEpoch++;show();$('error').textContent='';try{const data=await post('/api/skip',{mode:requestedMode,uuid:current.uuid});gameSyncEnabled=true;applyRoute(data.route,next?.uuid)}catch(error){$('error').textContent=error.message}finally{routeBusy=false;show()}}
async function stepBack(){if(routeBusy||optimizing||!activeRoute()?.skipped_count)return;const requestedMode=mode;routeBusy=true;routeEpoch++;show();$('error').textContent='';try{const data=await post('/api/back',{mode:requestedMode});gameSyncEnabled=true;applyRoute(data.route,data.restored_uuid)}catch(error){$('error').textContent=error.message}finally{routeBusy=false;show()}}
$('next').onclick=skipWaypoint;$('back').onclick=stepBack;
$('optimize').onclick=async()=>{if(optimizing||routeBusy)return;const destination=currentDestination(),requestedMode=mode;if(mode==='destination'&&!destination){$('error').textContent='Choose a POI or map point first';return}optimizing=true;routeEpoch++;show();$('optimize').textContent='Calculating route…';$('error').textContent='';try{const data=await post('/api/optimize',{mode,...(mode==='destination'?destinationBody(destination):{})},120000);gameSyncEnabled=true;nativeAttemptUuid=null;if(data.route){mode=requestedMode;$('routeMode').value=mode;applyRoute(data.route);const result=data.route.optimization;if(mode==='scrap')$('routeNote').textContent='Scrap round reordered using roads. '+(result?.unreachable?.length?'Unreachable stops placed last: '+result.unreachable.length+'.':'The order is now fixed.')}else if(requestedMode===mode&&currentDestination()?.uuid===destination.uuid){applyNavigation(data.navigation,destination.uuid);syncGameWaypoint()}if(compactLayout.matches)toggleMenu(false)}catch(error){$('error').textContent=error.message}finally{optimizing=false;$('optimize').textContent='Optimize route';show()}};
$('setGame').onclick=()=>{gameSyncEnabled=true;nativeAttemptUuid=null;syncGameWaypoint()};
async function syncGameWaypoint(){const destination=currentDestination();if(!gameSyncEnabled||!nativeReady||nativePending||!destination||nativeAttemptUuid===destination.uuid)return;nativePending=true;nativeAttemptUuid=destination.uuid;$('setGame').disabled=true;$('nativeStatus').textContent='Setting waypoint and GPS route in the game…';try{await post('/api/waypoint',destinationBody(destination));if(currentDestination()?.uuid===destination.uuid)$('nativeStatus').textContent='GPS waypoint and road route confirmed by Mad Max'}catch(error){if(currentDestination()?.uuid===destination.uuid)$('nativeStatus').textContent=error.message+' · Press IN GAME to retry'}finally{nativePending=false;$('setGame').disabled=!nativeReady||!currentDestination();if(currentDestination()?.uuid!==destination.uuid)syncGameWaypoint()}}
async function updateNativeStatus(){try{const response=await fetch('/api/native-status',{cache:'no-store',signal:AbortSignal.timeout(1500)}),status=await response.json();if(!response.ok)throw Error(status.error);nativeReady=Boolean(status.ready);$('setGame').disabled=!nativeReady||nativePending||!currentDestination();if(nativeReady){if(nativePid!==status.pid){nativePid=status.pid;nativeAttemptUuid=null;$('nativeStatus').textContent='GPS mod ready · choose a point or press IN GAME'}syncGameWaypoint()}else{$('nativeStatus').textContent=status.error||'GPS mod loading';nativePid=null}}catch{nativeReady=false;$('setGame').disabled=true;$('nativeStatus').textContent='No connection to GPS mod'}setTimeout(updateNativeStatus,2000)}
function renderLegends(){if(!legends)return;const query=$('legendSearch').value.toLocaleLowerCase(),filter=$('legendState').value,category=$('legendCategory').value,list=$('challengeList');list.replaceChildren();const rows=legends.challenges.filter(c=>(filter==='all'||c.state===filter)&&(!category||c.category_id===category)&&(!query||(c.name+' '+c.description).toLocaleLowerCase().includes(query)));for(const c of rows){const article=document.createElement('article');article.className='challenge';const title=document.createElement('strong');title.textContent=c.name;const description=document.createElement('p');description.textContent=c.description||'';const meta=document.createElement('div');meta.className='challenge-meta';const label=document.createElement('span');label.textContent=c.category+' · '+({completed:'completed',hidden:'locked',active:'active',unknown:'unknown'}[c.state]);const amount=document.createElement('span');amount.textContent=(c.display_current??'—')+' / '+(c.target??'—');meta.append(label,amount);article.append(title,description,meta);if(c.display_current!==null&&c.target>0){const progress=document.createElement('progress');progress.max=c.target;progress.value=c.display_current;progress.setAttribute('aria-label',c.name);article.append(progress)}if(c.repeatable&&c.current_repeats!==null){const repeats=document.createElement('small');repeats.className='muted';repeats.textContent='Repeats: '+c.current_repeats+' / '+c.max_repeats+' · current cycle '+c.current;article.append(repeats)}list.append(article)}const coverage=legends.coverage;$('legendSummary').textContent=rows.length+' shown · '+coverage.save_matched_challenges+'/'+coverage.catalog_challenges+' matched to autosave '+new Date(legends.saved_at).toLocaleTimeString('en-GB')+'. '+(coverage.errors.length?'Progress unreadable: '+coverage.errors.join('; '):'Updates when the game saves.');if(!rows.length){const empty=document.createElement('p');empty.className='muted';empty.textContent='No challenges match this filter.';list.append(empty)}}
for(const id of ['legendSearch','legendState','legendCategory'])$(id).addEventListener(id==='legendSearch'?'input':'change',renderLegends);
async function loadLegends(){if(legendPending||legends&&lastLegendSave===state?.saved_at)return;legendPending=true;const saveAtRequest=state?.saved_at;try{const response=await fetch('/api/legends'),data=await response.json();if(!response.ok)throw Error(data.error);legends=data;lastLegendSave=saveAtRequest;const selected=$('legendCategory').value,categories=new Map(data.challenges.map(c=>[c.category_id,c.category]));$('legendCategory').replaceChildren(new Option('All categories',''));for(const[id,label]of[...categories].sort((a,b)=>a[1].localeCompare(b[1])))$('legendCategory').append(new Option(label,id));$('legendCategory').value=selected;renderLegends();if(mode==='scavenging')show()}catch(error){$('legendSummary').textContent='Legend unavailable: '+error.message}finally{legendPending=false}}
async function updateScavengingRoute(){if(mode!=='scavenging'||scavengingPending||optimizing||routeBusy)return;scavengingPending=true;const epoch=routeEpoch;try{const response=await fetch('/api/route?mode=scavenging',{cache:'no-store',signal:AbortSignal.timeout(10000)}),data=await response.json();if(!response.ok)throw Error(data.error);if(epoch!==routeEpoch||optimizing||routeBusy)return;const revised=scavengingState&&data.route_revision!==scavengingState.route_revision,previous=scavengingState?.waypoints[scavengingCursor]?.uuid;scavengingError='';if(!scavengingState||data.source_revision!==scavengingState.source_revision||data.skip_revision!==scavengingState.skip_revision||revised)applyRoute(data,revised?null:previous);else{scavengingState=data;show()}}catch(error){if(epoch===routeEpoch){scavengingError=error.message;show()}}finally{scavengingPending=false}}
async function update(){if(optimizing||routeBusy)return;const epoch=routeEpoch;updateScavengingRoute();try{const response=await fetch('/api/route',{cache:'no-store',signal:AbortSignal.timeout(10000)}),data=await response.json();if(!response.ok)throw Error(data.error);if(epoch!==routeEpoch||optimizing||routeBusy)return;const revised=state&&data.route_revision!==state.route_revision,previous=state?.waypoints[cursor]?.uuid;if(!state||data.saved_at!==state.saved_at||data.skip_revision!==state.skip_revision||revised)applyRoute(data,revised?null:previous);else{state=data;show()}if(!$('legendsPane').hidden||mode==='scavenging')loadLegends()}catch(error){$('status').textContent='Waiting for save sync';$('error').textContent=error.message}}
resizeMap();setMode(mode);loadRoads();loadPois();update();updateLivePosition();updateNativeStatus();setInterval(update,2000);setInterval(showLivePosition,500);setInterval(updateNavigation,500);
updateVisibility();setInterval(updateVisibility,2000);
</script></body></html>"""


class SkipStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.uuids = self._load()
        self.revision = 0

    def _load(self):
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        uuids = data.get("uuids")
        if not isinstance(uuids, list) or any(not isinstance(value, str) for value in uuids):
            raise ValueError(f"{self.path}: invalid skipped waypoint data")
        return list(dict.fromkeys(uuids))

    def _write(self, uuids):
        temporary = self.path.with_name(f".{self.path.name}.tmp")
        temporary.write_text(json.dumps({"uuids": uuids}, separators=(",", ":")) + "\n", encoding="utf-8")
        os.replace(temporary, self.path)

    def snapshot(self):
        with self.lock:
            return frozenset(self.uuids), self.revision, len(self.uuids)

    def skip(self, waypoint_uuid):
        with self.lock:
            if waypoint_uuid not in self.uuids:
                updated = [*self.uuids, waypoint_uuid]
                self._write(updated)
                self.uuids = updated
                self.revision += 1

    def undo(self):
        with self.lock:
            if not self.uuids:
                return None
            restored = self.uuids[-1]
            updated = self.uuids[:-1]
            self._write(updated)
            self.uuids = updated
            self.revision += 1
            return restored


class RouteState:
    def __init__(self, game_dir, save, passes, itinerary_path=None, *, location_source=None):
        self.game_dir = game_dir
        self.save = save
        self.passes = passes
        self.location_source = location_source
        self.kind = "scavenging" if location_source is not None else "scrap"
        self.economy = None if location_source is not None else economy_data(game_dir)
        self.bounds = MAP_BOUNDS
        self.skips = SkipStore(SKIP_FILE.with_name("scavenging-skips.json") if location_source is not None else SKIP_FILE)
        default_itinerary = "scavenging-itinerary.json" if location_source is not None else "route-itinerary.json"
        self.itinerary_path = Path(itinerary_path) if itinerary_path else SKIP_FILE.with_name(default_itinerary)
        self.itinerary = None
        self.route_revision = "0"
        self.optimization = None
        if self.itinerary_path.exists():
            saved_itinerary = json.loads(self.itinerary_path.read_text(encoding="utf-8"))
            if saved_itinerary.get("save") == str(Path(save).resolve()):
                itinerary = saved_itinerary.get("uuids")
                if (not isinstance(itinerary, list) or any(not isinstance(value, str) for value in itinerary)
                        or len(set(itinerary)) != len(itinerary)):
                    raise ValueError(f"{self.itinerary_path}: invalid route itinerary")
                self.itinerary = itinerary
                self.route_revision = str(saved_itinerary.get("revision", "0"))
                self.optimization = saved_itinerary.get("optimization")
        self.lock = threading.RLock()
        self.mtime_ns = None
        self.skip_revision = None
        self.source_revision = None
        self.snapshot = None

    def _write_itinerary(self, itinerary):
        temporary = self.itinerary_path.with_name(f".{self.itinerary_path.name}.tmp")
        temporary.write_text(json.dumps({"save": str(Path(self.save).resolve()), "uuids": itinerary,
                                         "revision": self.route_revision, "optimization": self.optimization},
                                        separators=(",", ":")) + "\n", encoding="utf-8")
        os.replace(temporary, self.itinerary_path)
        self.itinerary = itinerary

    def optimize(self, origin, road_network):
        with self.lock:
            current = self.current()
            result = road_network.optimize(origin, current["waypoints"], self.passes)
            if result["status"] == "no_route":
                raise ValueError("No connected road route from your current position")
            ordered = [point["uuid"] for point in result["waypoints"]]
            ordered.extend(result["unreachable"])
            included = set(ordered)
            ordered.extend(value for value in self.itinerary if value not in included)
            self.route_revision = str(time.time_ns())
            self.optimization = {key: value for key, value in result.items() if key != "waypoints"}
            self.optimization["created_at"] = datetime.now(timezone.utc).isoformat()
            self._write_itinerary(ordered)
            self.snapshot = None
            return self.current()

    def current(self):
        with self.lock:
            source = self.location_source() if self.location_source is not None else None
            stat = os.stat(self.save)
            skipped, skip_revision, skipped_count = self.skips.snapshot()
            if (self.snapshot is None or stat.st_mtime_ns != self.mtime_ns
                    or skip_revision != self.skip_revision
                    or source is not None and source["revision"] != self.source_revision):
                if source is None:
                    start, rows, total = plan_route(self.game_dir, self.save, self.passes, self.economy, self.itinerary)
                else:
                    # The game's active location set can change; surviving stops
                    # retain their order. Inactive locations are not labeled completed.
                    available = {point["uuid"]: point for point in source["points"]}
                    known = set(self.itinerary or [])
                    ordered = [value for value in self.itinerary or [] if value in available]
                    ordered.extend(value for value in available if value not in known)
                    rows = [{**available[value], "order": index + 1} for index, value in enumerate(ordered)]
                    start, total = None, None
                itinerary = list(self.itinerary or [])
                known = set(itinerary)
                itinerary.extend(row["uuid"] for row in rows if row["uuid"] not in known)
                if self.itinerary != itinerary:
                    self._write_itinerary(itinerary)
                rows = [row for row in rows if row["uuid"] not in skipped]
                self.snapshot = {"kind": self.kind, "player": start, "next": rows[0] if rows else None, "waypoints": rows,
                                 "remaining": len(rows), "skipped_count": skipped_count,
                                 "skip_revision": skip_revision, "route_distance": total, "bounds": self.bounds,
                                 "route_revision": self.route_revision, "optimization": self.optimization,
                                 "saved_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()}
                if source is not None:
                    self.source_revision = source["revision"]
                    self.snapshot.update(source_revision=self.source_revision, active_count=len(source["points"]),
                                         source=source["source"])
                self.mtime_ns = stat.st_mtime_ns
                self.skip_revision = skip_revision
            return self.snapshot

    def skip(self, waypoint_uuid):
        with self.lock:
            if not isinstance(waypoint_uuid, str) or not any(
                    row["uuid"] == waypoint_uuid for row in self.current()["waypoints"]):
                raise ValueError("Unknown waypoint")
            self.skips.skip(waypoint_uuid)
            return self.current()

    def undo(self):
        with self.lock:
            restored = self.skips.undo()
            if restored is None:
                raise ValueError("No skipped waypoint")
            return restored, self.current()




def handler(state):
    live_position = LivePosition(state.game_dir)
    road_network = RoadNetwork(state.game_dir)
    native_waypoint = NativeWaypoint(state.game_dir)
    token_path = SKIP_FILE.with_name("waypoint-token")
    try:
        waypoint_token = token_path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        waypoint_token = secrets.token_urlsafe(24)
        with os.fdopen(os.open(token_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as token_file:
            token_file.write(waypoint_token + "\n")

    @lru_cache(maxsize=1)
    def poi_catalog():
        return MapPOIs(state.game_dir)

    @lru_cache(maxsize=1)
    def map_visibility():
        snapshot = poi_catalog().snapshot(state.save)
        return LiveMapVisibility(live_position, snapshot["points"], snapshot["exclusions"])

    @lru_cache(maxsize=1)
    def scavenging_route():
        points = {point["source_id"]: point for point in poi_catalog().snapshot(state.save)["points"]
                  if point["source"] == "mapicons" and point["type"] == "62"}

        def source():
            snapshot = map_visibility().current()
            return {"revision": snapshot["scavenging_revision"], "source": snapshot["source"],
                    "points": [points[value] for value in snapshot["scavenging_ids"]]}

        return RouteState(state.game_dir, state.save, state.passes, location_source=source)

    def route_for_mode(kind):
        if kind == "scrap":
            return state
        if kind == "scavenging":
            return scavenging_route()
        raise ValueError("Choose a scrap round or scavenging round")

    @lru_cache(maxsize=1)
    def poi_payload():
        snapshot = poi_catalog().snapshot(state.save)
        fields = ("uuid", "type", "x", "y", "z", "name", "description", "state", "icon", "position_kind", "source", "source_id")
        payload = {"points": [{key: point[key] for key in fields} for point in snapshot["points"]],
                   "types": snapshot["types"], "coverage": snapshot["coverage"]}
        return json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()

    @lru_cache(maxsize=1)
    def legend_catalog():
        return LegendProgress(state.game_dir)

    @lru_cache(maxsize=1)
    def legend_payload(mtime_ns):
        snapshot = legend_catalog().snapshot(state.save)
        snapshot["saved_at"] = datetime.fromtimestamp(mtime_ns / 1e9, timezone.utc).isoformat()
        return json.dumps(snapshot, separators=(",", ":"), allow_nan=False).encode()

    def destination_from(request, origin):
        waypoint_uuid = request.get("uuid")
        if waypoint_uuid is not None:
            if not isinstance(waypoint_uuid, str):
                raise ValueError("Invalid waypoint")
            point = next((point for point in state.current()["waypoints"] if point["uuid"] == waypoint_uuid), None)
            if point is None:
                point = poi_catalog().get(waypoint_uuid)
            if point is None:
                raise ValueError("Unknown waypoint")
            return point
        point = request.get("point")
        if not isinstance(point, dict):
            raise ValueError("Choose a destination first")
        try:
            x, z = float(point["x"]), float(point["z"])
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError("Invalid map point") from error
        if not (math.isfinite(x) and math.isfinite(z) and -16384 <= x <= 16384 and -16384 <= z <= 16384):
            raise ValueError("Map point outside world bounds")
        route = road_network.route(origin, {"x": x, "z": z})
        if not route["access_end"]:
            raise ValueError("No road found near this map point")
        target = route["access_end"][-1]
        return {**target, "uuid": f"custom:{x:.6f}:{z:.6f}", "name": "Custom map point",
                "type": "custom", "height_source": "nearest_road", "point": {"x": x, "z": z}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def request_json(self):
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError as error:
                raise ValueError("Invalid request") from error
            if not 0 < content_length <= 4096:
                raise ValueError("Invalid request")
            data = json.loads(self.rfile.read(content_length))
            if not isinstance(data, dict):
                raise ValueError("Invalid request")
            return data


        def send_bytes(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                self.send_bytes(200, "text/html; charset=utf-8", PAGE.replace("__WAYPOINT_TOKEN__", waypoint_token).encode())
                return
            if path == "/api/native-status":
                self.send_bytes(200, "application/json", json.dumps(native_waypoint.status()).encode())
                return
            if path in ("/api/pois", "/api/legends"):
                try:
                    payload = poi_payload() if path == "/api/pois" else legend_payload(os.stat(state.save).st_mtime_ns)
                    self.send_bytes(200, "application/json", payload)
                except (OSError, ValueError) as error:
                    self.send_bytes(503, "application/json", json.dumps({"error": str(error)}).encode())
                return
            if path == "/api/map-visibility":
                try:
                    self.send_bytes(200, "application/json", json.dumps(map_visibility().current()).encode())
                except (OSError, ValueError) as error:
                    self.send_bytes(503, "application/json", json.dumps({"error": str(error)}).encode())
                return
            if path == "/api/position":
                try:
                    self.send_bytes(200, "application/json", json.dumps(live_position.current()).encode())
                except (OSError, ValueError) as error:
                    self.send_bytes(503, "application/json", json.dumps({"error": str(error)}).encode())
                return
            if path == "/api/route":
                try:
                    kind = parse_qs(urlparse(self.path).query).get("mode", ["scrap"])[0]
                    self.send_bytes(200, "application/json", json.dumps(route_for_mode(kind).current(), separators=(",", ":")).encode())
                except (OSError, ValueError) as error:
                    self.send_bytes(503, "application/json", json.dumps({"error": str(error)}).encode())
                return
            if path == "/api/navigation":
                try:
                    query = parse_qs(urlparse(self.path).query)
                    request = {"uuid": query["uuid"][0]} if "uuid" in query else {
                        "point": {"x": query.get("x", [""])[0], "z": query.get("z", [""])[0]}}
                    origin = live_position.current()
                    destination = destination_from(request, origin)
                    result = road_network.route(origin, destination)
                    result.update(uuid=destination["uuid"], origin=origin, destination=destination)
                    self.send_bytes(200, "application/json", json.dumps(result, separators=(",", ":"), allow_nan=False).encode())
                except (OSError, ValueError) as error:
                    self.send_bytes(503, "application/json", json.dumps({"error": str(error)}).encode())
                return
            if path.startswith("/assets/"):
                asset = (ASSET_ROOT / unquote(path.removeprefix("/assets/"))).resolve()
                if ASSET_ROOT not in asset.parents or not asset.is_file():
                    self.send_error(404)
                    return
                self.send_bytes(200, mimetypes.guess_type(asset.name)[0] or "application/octet-stream", asset.read_bytes())
                return
            self.send_error(404)

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                origin = self.headers.get("Origin")
                if ((path == "/api/waypoint" and not secrets.compare_digest(
                            self.headers.get("X-Waypoint-Token", ""), waypoint_token))
                        or self.headers.get_content_type() != "application/json"
                        or (origin is not None and (urlparse(origin).scheme != "http"
                                                   or urlparse(origin).netloc != self.headers.get("Host")))):
                    self.send_bytes(403, "application/json", json.dumps({"error": "Refresh the app to allow changes"}).encode())
                    return
                body = self.request_json()
                if path == "/api/skip":
                    response = {"route": route_for_mode(body.get("mode", "scrap")).skip(body.get("uuid"))}
                elif path == "/api/back":
                    restored, route = route_for_mode(body.get("mode", "scrap")).undo()
                    response = {"restored_uuid": restored, "route": route}
                elif path == "/api/waypoint":
                    origin = live_position.current()
                    response = native_waypoint.place(destination_from(body, origin))
                elif path == "/api/optimize":
                    origin = live_position.current()
                    if body.get("mode") in ("scrap", "scavenging"):
                        response = {"route": route_for_mode(body["mode"]).optimize(origin, road_network)}
                    elif body.get("mode") == "destination":
                        destination = destination_from(body, origin)
                        navigation = road_network.route(origin, destination)
                        navigation.update(uuid=destination["uuid"], origin=origin, destination=destination)
                        response = {"navigation": navigation}
                    else:
                        raise ValueError("Choose scrap, scavenging or a custom destination")
                else:
                    self.send_error(404)
                    return
                self.send_bytes(200, "application/json", json.dumps(response, separators=(",", ":")).encode())
            except (OSError, ValueError, json.JSONDecodeError) as error:
                self.send_bytes(400, "application/json", json.dumps({"error": str(error)}).encode())
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_dir")
    parser.add_argument("save")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--two-opt-passes", type=int, default=3)
    args = parser.parse_args()
    state = RouteState(args.game_dir, args.save, args.two_opt_passes)
    server = ThreadingHTTPServer((args.host, args.port), handler(state))
    print(f"Dashboard: http://{args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
