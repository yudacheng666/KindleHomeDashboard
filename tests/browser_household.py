"""Targeted real Chromium integration, using local fictional content only.

Run on a standard Linux runner with Chrome and ChromeDriver preinstalled.
No third-party Python packages or external provider calls.
"""
import base64
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import Request, urlopen

from dashboard.household import Household
from dashboard.http_api import API, LocalServer
from dashboard.runtime import Runtime
from dashboard.service import BusService
from dashboard.weather_service import WeatherService
from test_weather_service import ENV, q_current, meteo


def main():
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    driver = shutil.which("chromedriver") or os.path.join(
        os.environ.get("CHROMEWEBDRIVER", ""), "chromedriver")
    assert chrome and os.path.isfile(driver), "Chrome/driver missing"
    def wd(path, body=None, method=None):
        raw = None if body is None else json.dumps(body).encode()
        req = Request("http://127.0.0.1:9515"+path, data=raw, method=method,
                      headers={"Content-Type":"application/json"})
        with urlopen(req, timeout=45 if path == "/session" else 15) as response:
            return json.load(response)["value"]

    def wait(fn):
        for _ in range(80):
            if fn():
                return
            time.sleep(.15)
        raise AssertionError("Expected browser state not reached")

    def ready():
        try:
            return wd("/status").get("ready")
        except Exception:
            return False

    with TemporaryDirectory() as directory:
        now = datetime(2026, 1, 5, 0, tzinfo=timezone.utc)
        home = Household(directory)
        bus = BusService(directory, enabled=False)
        runtime = Runtime(bus, clock=lambda:now)
        reader, admin = token_urlsafe(32), token_urlsafe(32)
        weather_calls=[]
        def fake_weather(url, headers):
            weather_calls.append(url)
            if "/geo/v2/city/lookup" in url:
                return {"code":"200","location":[{"name":"Fictional district","adm1":"Fictional province","lat":"1.23","lon":"2.34"},{"name":"Fictional district","adm1":"Other province","lat":"3.45","lon":"4.56"}]}
            current=q_current(now)
            current["temperature"]["value"]=22
            return current
        weather=WeatherService(directory,ENV,clock=lambda:now,q_transport=fake_weather,backup_transport=lambda u,h:meteo())
        from dashboard.driving_service import DrivingService
        from test_driving import reply
        import struct, zlib
        def png_chunk(kind, data):
            return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data))
        # Abstract fictional road grid; no actual geography or map imagery.
        pixels=[]
        for y in range(360):
            row=bytearray()
            for x in range(600):
                shade=235
                if x%83<3 or (y+x//3)%67<3 or (x+y//2)%119<3:
                    shade=190
                if abs(y-(280-x//3))<4 and 70<x<520:
                    shade=35
                if (x-70)**2+(y-257)**2<64 or (x-520)**2+(y-107)**2<64:
                    shade=20
                row.append(shade)
            pixels.append(b"\x00"+bytes(row))
        map_png=b"\x89PNG\r\n\x1a\n"+png_chunk(b"IHDR",struct.pack(">IIBBBBB",600,360,8,0,0,0,0))+png_chunk(b"IDAT",zlib.compress(b"".join(pixels)))+png_chunk(b"IEND",b"")
        driving_replies=[reply(2580,3000,4800),reply(3900,3960,4800),reply(600,1200,4800)]
        driving_calls=[]
        def fake_driving(url,headers):
            index=len(driving_calls);driving_calls.append(True)
            return driving_replies[min(index,len(driving_replies)-1)]
        driving=DrivingService(directory,{"KHD_AMAP_KEY":"placeholder_test_credential"},
            clock=lambda:now,transport=fake_driving,
            image_transport=lambda u:("image/png",map_png))
        with LocalServer(API(runtime, reader, admin, household=home, weather=weather, driving=driving), 0) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            proc = subprocess.Popen(
                [driver, "--port=9515", "--allowed-ips=127.0.0.1"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            sid = None
            try:
                wait(ready)
                session = wd("/session", {"capabilities":{"alwaysMatch":{
                    "browserName":"chrome","goog:chromeOptions":{
                        "binary":chrome,"args":["--headless=new","--no-sandbox",
                        "--disable-dev-shm-usage","--window-size=600,800"]}}}})
                sid = session["sessionId"]
                def js(script, args=()):
                    return wd("/session/"+sid+"/execute/sync", {"script":script,"args":list(args)})
                def go(path):
                    wd("/session/"+sid+"/url", {"url":"http://127.0.0.1:"+str(server.server_port)+path})
                    wait(lambda:js("return !!document.getElementById('connect').onclick"))
                def click(id):
                    js("document.getElementById(arguments[0]).click()", [id])
                def button(root, label):
                    js("""var b=Array.from(document.getElementById(arguments[0]).querySelectorAll('button')).find(
                       (function(label){return function(x){return x.textContent===label;};})(arguments[1]));
                       if(!b)throw Error('Button missing');b.click();""", [root,label])
                def text_in(id, value):
                    return js("var n=document.getElementById(arguments[0]);return !!n&&n.textContent.indexOf(arguments[1])>=0",[id,value])
                go("/home")
                js("document.getElementById('token').value=arguments[0];document.getElementById('mode').value='admin';",[admin])
                click("connect")
                wait(lambda:js("return document.getElementById('home').className!=='hidden'"))
                click("tasks")
                # Admin's today view can still be loading; repeat harmless tab click.
                wait(lambda:js("document.getElementById('tasks').click();return document.getElementById('content').textContent.indexOf('新增待办')>=0"))
                button("content","新增待办")
                js("document.querySelector('#editor input').value='Fictional browser task'")
                button("editor","保存")
                wait(lambda:len(home.view("2026-01-05")["tasks"])==1)
                wait(lambda:text_in("content","Fictional browser task"))
                # Add linked content through the local model to exercise display
                # without duplicating all management interactions in the browser.
                task=home.view("2026-01-05")["tasks"][0]
                home.add_poster("Fictional reminder",None,"2026-01-05",task_id=task["id"])
                home.set_menu("2026-01-05","dinner",["Fictional dish"],["Fictional ingredient"])
                home.import_ingredients("2026-01-05","2026-01-05")
                click("posters")
                wait(lambda:text_in("content","保存轮播设置"))
                button("content","保存轮播设置")
                js("var a=document.querySelectorAll('#editor select');a[0].value='120';a[1].value='true'")
                button("editor","保存")
                wait(lambda:home.view("2026-01-05")["display_settings"]["autoplay"])
                wait(lambda:js("return document.getElementById('editor').className==='hidden'"))
                # Move a separate fictional meal in the actual editor without
                # disturbing the dinner used by the display regression.
                home.set_menu("2026-01-05","breakfast",["Fictional breakfast"])
                click("menus")
                wait(lambda:text_in("content","Fictional breakfast"))
                assert js("return document.querySelectorAll('#content .menu-date').length===1 && document.querySelectorAll('#content .menu-today').length===1")
                js("var rows=document.querySelectorAll('#content .item');for(var i=0;i<rows.length;i++){if(rows[i].textContent.indexOf('Fictional breakfast')>=0){rows[i].querySelector('button').click();break;}}")
                assert js("return !document.querySelector('#editor input').disabled && !document.querySelector('#editor select').disabled")
                js("document.querySelector('#editor input').value='2026-01-06';document.querySelector('#editor select').value='lunch'")
                button("editor","保存")
                wait(lambda:len(home.menus_between("2026-01-06","2026-01-06"))==1)
                wait(lambda:text_in("content","Fictional breakfast"))
                assert home.menus_between("2026-01-06","2026-01-06")[0]["meal"]=="lunch"
                assert all(m["meal"]!="breakfast" for m in home.menus_between("2026-01-05","2026-01-05"))
                # The save closes the editor and starts an asynchronous reload.
                # Tab clicks are deliberately ignored while that request is busy.
                wait(lambda:js("return document.getElementById('editor').className==='hidden'"))
                # Retry the idempotent navigation until the reload has finished.
                wait(lambda:js("if(document.getElementById('content').textContent.indexOf('家庭菜单维护')>=0)return true;document.getElementById('catalog').click();return false"))
                # Catalog management and mixed point-select/manual weekly entry.
                button("content","新增菜品")
                js("document.querySelector('#editor input').value='Fictional catalog dish'")
                button("editor","保存")
                wait(lambda:len(home.manage("2026-01-05")["catalog"]["dishes"])==1)
                wait(lambda:text_in("content","Fictional catalog dish"))
                click("menus")
                wait(lambda:text_in("content","Fictional dish"))
                button("content","快捷排餐")
                wait(lambda:text_in("quickStatus","已同步"))
                button("editor","Fictional catalog dish")
                wait(lambda:"Fictional catalog dish" in home.menus_between("2026-01-06","2026-01-06")[-1]["dishes"])
                wait(lambda:text_in("quickStatus","已同步"))
                # A second top-level browser window (not an iframe: CSP forbids embedding).
                first_window=wd("/session/"+sid+"/window")
                second_window=wd("/session/"+sid+"/window/new",{"type":"window"})["handle"]
                wd("/session/"+sid+"/window",{"handle":second_window})
                go("/home#menus")
                js("document.getElementById('token').value=arguments[0];document.getElementById('mode').value='admin';",[admin])
                click("connect")
                wait(lambda:text_in("content","Fictional dish"))
                button("content","快捷排餐")
                wait(lambda:text_in("quickStatus","已同步"))
                js("Array.from(document.querySelectorAll('#editor .week-days button')).find(b=>b.textContent.indexOf('01-06')>=0).click()")
                wait(lambda:text_in("editor","Fictional catalog dish"))
                js("document.getElementById('quickManual').value='Fictional manual dish'")
                button("editor","添加菜品")
                wait(lambda:text_in("editor","Fictional manual dish") and text_in("quickStatus","已同步"))
                assert "Fictional manual dish" in home.menus_between("2026-01-06","2026-01-06")[-1]["dishes"]
                catalog=home.manage("2026-01-05")["catalog"]
                other=next(c["id"] for c in catalog["categories"] if c["name"]=="其他")
                assert any(d["name"]=="Fictional manual dish" and d["category"]==other for d in catalog["dishes"])
                # Resume the first window; its immediate foreground read must see the new dish.
                wd("/session/"+sid+"/window",{"handle":first_window})
                wait(lambda:text_in("editor","Fictional manual dish"))
                wait(lambda:text_in("quickStatus","已同步"))
                js("var r=Array.from(document.querySelectorAll('.shared-dish')).find(n=>n.textContent.indexOf('Fictional catalog dish')>=0);r.querySelector('button').click()")
                wait(lambda:not text_in("editor","Fictional catalog dish") or not js("return Array.from(document.querySelectorAll('.shared-dish')).some(n=>n.textContent.indexOf('Fictional catalog dish')>=0)"))
                wait(lambda:text_in("quickStatus","已同步"))
                wd("/session/"+sid+"/window",{"handle":second_window})
                wait(lambda:js("return !Array.from(document.querySelectorAll('.shared-dish')).some(n=>n.textContent.indexOf('Fictional catalog dish')>=0)"))
                assert text_in("editor","Fictional manual dish")
                wd("/session/"+sid+"/window",method="DELETE")
                wd("/session/"+sid+"/window",{"handle":first_window})
                button("editor","完成排餐")
                wait(lambda:text_in("content","Fictional manual dish"))
                button("content","快捷排餐")
                wait(lambda:text_in("quickStatus","已同步"))
                button("editor","下一周")
                wait(lambda:text_in("quickStatus","已同步"))
                js("document.getElementById('quickDate').value='2030-01-01'")
                button("editor","跳转")
                wait(lambda:text_in("quickStatus","已同步"))
                js("document.getElementById('quickManual').value='Fictional future dish'")
                button("editor","添加菜品")
                wait(lambda:len(home.menus_between("2030-01-01","2030-01-01"))==1)
                wait(lambda:text_in("quickStatus","已同步"))
                button("editor","回到今日")
                wait(lambda:text_in("quickStatus","已同步"))
                button("editor","完成排餐")
                wait(lambda:text_in("content","Fictional dish"))
                click("catalog")
                wait(lambda:text_in("content","家庭菜单维护"))
                button("content","其他")
                js("var a=document.querySelectorAll('#content input[type=checkbox]');for(var i=0;i<a.length;i++)a[i].checked=true")
                button("content","移动所选菜品")
                wait(lambda:all(d["category"]!=other for d in home.manage("2026-01-05")["catalog"]["dishes"]))
                wait(lambda:text_in("content","暂无菜品"))
                click("displaySettings")
                button("content","菜单展示范围")
                js("var m=document.querySelector('#editor select');m.value='custom';m.onchange();document.querySelector('#editor input').value='14'")
                button("editor","保存")
                wait(lambda:home.view("2026-01-05")["menu_display"]["days"]==14)
                wait(lambda:js("return document.getElementById('editor').className==='hidden'"))
                # Restore the default to keep subsequent existing weekly view assertions.
                button("content","菜单展示范围")
                js("var m=document.querySelector('#editor select');m.value='week';m.onchange()")
                button("editor","保存")
                wait(lambda:home.view("2026-01-05")["menu_display"]["mode"]=="week")
                wait(lambda:js("return document.getElementById('editor').className==='hidden'"))
                # Existing dinner: save must explain conflict beside the button and preserve the draft.
                click("menus")
                wait(lambda:text_in("content","Fictional dish"))
                button("content","新增菜单")
                js("document.querySelector('#editor input').value='2026-01-05';document.querySelector('#editor textarea').value='Fictional added dish'")
                button("editor","保存")
                wait(lambda:text_in("menuSaveStatus","已有菜单"))
                assert js("return document.querySelector('#editor textarea').value==='Fictional added dish'")
                assert home.menus_between("2026-01-05","2026-01-05")[0]["dishes"]==["Fictional dish"]
                button("editor","追加到已有菜单")
                wait(lambda:js("return document.getElementById('editor').className==='hidden'"))
                wait(lambda:text_in("content","Fictional added dish"))
                meal=home.menus_between("2026-01-05","2026-01-05")[0]
                assert meal["dishes"]==["Fictional dish","Fictional added dish"] and meal["ingredients"]==["Fictional ingredient"]
                # An unused date saves directly, without a redundant confirmation dialog.
                button("content","新增菜单")
                js("document.querySelector('#editor input').value='2026-01-07';document.querySelector('#editor textarea').value='Fictional new meal'")
                button("editor","保存")
                wait(lambda:text_in("content","Fictional new meal"))
                assert home.menus_between("2026-01-07","2026-01-07")[0]["dishes"]==["Fictional new meal"]
                click("logout")
                wait(lambda:js("return document.getElementById('home').className==='hidden'"))
                go("/")
                js("document.getElementById('token').value=arguments[0]",[reader])
                click("connect")
                wait(lambda:text_in("body","Fictional browser task"))
                assert js("return document.getElementById('body').className==='overview-page' && !document.querySelector('.task-complete')")
                assert js("return !!document.querySelector('#body .overview-bus') && document.getElementById('overviewWeather').className!=='hidden' && !document.querySelector('#body .weather-main')")
                assert js("return document.documentElement.scrollWidth<=window.innerWidth")
                click("settings");click("returnDisplay")
                js("document.getElementById('tasksMode').click()")
                wait(lambda:text_in("heading","待办清单"))
                assert text_in("body","Fictional browser task")
                assert js("return !document.querySelector('.task-complete')")
                assert js("return getComputedStyle(document.getElementById(\'settingsPanel\')).display===\'none\'")
                click("settings")
                assert js("return getComputedStyle(document.getElementById(\'displayContent\')).display===\'none\' && getComputedStyle(document.getElementById(\'settingsPanel\')).display!==\'none\'")
                assert js("return document.getElementById(\'manageLink\').getAttribute(\'href\')===\'/bus#return-tasks\'")
                click("weatherLoad")
                wait(lambda:text_in("weatherSettingStatus","需要管理权限"))
                click("returnDisplay")
                assert text_in("heading","待办清单")
                click("postersMode");assert text_in("heading","Fictional reminder")
                assert text_in("pause","暂停轮播")
                click("menusMode");assert text_in("body","Fictional dish")
                assert js("return document.querySelectorAll('#body .menu-date').length===3 && document.querySelectorAll('#body .menu-today').length===1")
                assert js("return document.querySelector('#body .menu-date').textContent==='2026-01-05今日'")
                assert not text_in("body","Fictional ingredient")
                click("busMode")
                wait(lambda:text_in("body","公交自动更新已关闭"))
                assert not text_in("body","Fictional")
                click("tasksMode")
                wait(lambda:text_in("heading","待办清单"))
                assert js("return document.getElementById('login').className==='hidden'")
                click("logout")
                assert js("return document.getElementById('body').textContent==='' && document.getElementById('display').className==='hidden'")
                # Direct mode preview, isolated loopback only. The same static
                # pages must open without typing credentials.
                server.api.direct = True
                server.api.admin_token = None
                go("/display")
                wait(lambda:text_in("heading","待办清单"))
                click("weatherMode")
                wait(lambda:text_in("body","天气未启用"))
                click("settings");click("weatherLoad")
                wait(lambda:text_in("weatherSettingStatus","已读取"))
                assert js("return getComputedStyle(document.getElementById('settingsDetail')).display!=='none' && getComputedStyle(document.getElementById('drivingDetail')).display==='none'")
                js("document.getElementById('weatherKeyword').value='Fictional';document.getElementById('weatherEnabled').checked=true;document.getElementById('weatherConsent').checked=true")
                click("weatherSearch")
                wait(lambda:text_in("weatherResults","Fictional province"))
                assert text_in("weatherResults","Other province")
                js("document.querySelector('#weatherResults button').click()")
                assert text_in("weatherSelected","Fictional district")
                assert js("return document.getElementById('weatherLat').value==='1.23'")
                assert len(weather_calls)==1
                click("weatherSave")
                wait(lambda:text_in("weatherSettingStatus","已保存"))
                assert weather.settings_view()["enabled"] and len(weather_calls)==1
                weather.step()
                click("returnDisplay");click("tasksMode");click("weatherMode")
                wait(lambda:text_in("body","22°C"))
                assert not text_in("body","和风天气") and len(weather_calls)==2
                assert not text_in("body","观测 ")
                click("settings");click("weatherLoad")
                wait(lambda:text_in("weatherSettingStatus","已读取"))
                assert js("return document.getElementById('weatherEnabled').checked")
                click("weatherAdd");click("weatherManual")
                js("document.getElementById('weatherName').value='Fictional custom';document.getElementById('weatherLat').value='3.45';document.getElementById('weatherLon').value='4.56'")
                click("weatherSave")
                wait(lambda:text_in("weatherSettingStatus","已保存"))
                assert weather.settings_view()["additional"]==[{"name":"Fictional custom","latitude":3.45,"longitude":4.56}]
                for _ in range(12): weather.step()
                click("returnDisplay");click("tasksMode");click("weatherMode")
                wait(lambda:text_in("heading","Fictional district"))
                assert text_in("index","1 / 2")
                assert not text_in("body","Fictional custom")
                assert weather.read()["additional"][0]["sections"]["current"]["status"]=="available"
                click("settings");click("weatherNext")
                wait(lambda:text_in("heading","Fictional custom"))
                assert text_in("index","2 / 2")
                assert not text_in("body","主地点")
                assert not text_in("body","Fictional district")
                click("settings");click("weatherLoad")
                wait(lambda:text_in("weatherSettingStatus","已读取"))
                js("document.querySelectorAll('#weatherLocations button')[1].click()")
                click("weatherMoveUp");click("weatherSave")
                wait(lambda:text_in("weatherSettingStatus","已保存"))
                assert weather.settings_view()["name"]=="Fictional custom"
                assert weather.settings_view()["additional"][0]["name"]=="Fictional district"
                js("document.querySelectorAll('#weatherLocations button')[1].click()")
                click("weatherRemove");click("weatherSave")
                wait(lambda:text_in("weatherSettingStatus","已保存"))
                assert weather.settings_view()["additional"]==[]
                js("document.getElementById('weatherName').value='Unsaved example';window.confirm=function(){return false;}")
                click("settingsBack")
                assert js("return getComputedStyle(document.getElementById('weatherDetail')).display!=='none'")
                js("window.confirm=function(){return true;}")
                click("settingsBack")
                assert js("return getComputedStyle(document.getElementById('settingsDetail')).display==='none'")
                click("weatherLoad")
                wait(lambda:text_in("weatherSettingStatus","已读取"))
                assert js("return document.getElementById('weatherName').value==='Fictional custom'")
                click("settingsBack")
                click("drivingLoad")
                wait(lambda:text_in("drivingSettingStatus","已读取"))
                js("document.getElementById('drivingEnabled').checked=true;document.getElementById('drivingConsent').checked=true;document.getElementById('drivingMapPermission').checked=true")
                for i in range(3):
                    click("drivingAdd")
                    js("""var g=document.querySelectorAll('#drivingGroups > section')[arguments[0]], fields=g.querySelectorAll('input[type=text]');
                        fields[0].value='Example '+arguments[0];fields[1].value='1,2';fields[2].value=(arguments[0]+2)+',3';
                        fields[5].value='00:00';fields[6].value='24:00';""",[i])
                click("drivingSave")
                wait(lambda:text_in("drivingSettingStatus","已保存"))
                assert len(driving.settings_view()["groups"])==3
                assert js("return document.querySelectorAll('#drivingGroups > section:not(.hidden)').length===1")
                js("document.querySelectorAll('#drivingLocations button')[2].click()")
                assert js("return !document.querySelectorAll('#drivingGroups > section')[2].classList.contains('hidden')")
                for _ in range(3): driving.step()
                click("returnDisplay");click("drivingMode")
                wait(lambda:js("return document.querySelectorAll('#body .driving-group').length===3"))
                wait(lambda:js("return Array.from(document.querySelectorAll('#body .driving-map img')).length===3 && Array.from(document.querySelectorAll('#body .driving-map img')).every(function(x){return x.complete&&x.naturalWidth>0;})"))
                assert text_in("body","10分钟") and text_in("body","20分钟") and text_in("body","1小时20分钟")
                click("settings");click("drivingLoad")
                wait(lambda:text_in("drivingSettingStatus","已读取"))
                assert js("return document.querySelectorAll('#drivingGroups > section').length===3")
                assert js("return document.getElementById('drivingSave').parentNode.nextElementSibling.id==='drivingSettingStatus'")
                # The last location save invalidates weather caches; populate the fictional current view again.
                for _ in range(6): weather.step()
                assert weather.read()["sections"]["current"]["status"]=="available"
                # A second date makes the alignment regression meaningful.
                footer_task=home.add_task("Fictional future footer task "+"long text "*8,"2026-01-06")
                click("returnDisplay")
                click("overviewMode")
                wait(lambda:js("return document.querySelectorAll('#body .overview-driving-card').length===2 && document.querySelectorAll('#body .overview-driving-map img').length===2 && document.querySelector('#body .overview-bus')!==null"))
                assert text_in("body","另 1 个目的地") and not text_in("body","全部路线")
                assert text_in("body","1小时20分钟")
                assert js("""return Array.from(document.querySelectorAll('#body .overview-driving-card .driving-foot,#body .overview-bus .note')).every(function(n){return !/更新\s+\d\d:\d\d|数据更新于|更新于\s/.test(n.textContent);})""")
                assert js("""return Array.from(document.querySelectorAll('#body .driving-reverse')).length===2 &&
                  Array.from(document.querySelectorAll('#body .driving-reverse')).every(function(b){
                    var a=b.getBoundingClientRect(),i=b.parentNode.querySelector('img').getBoundingClientRect();
                    return a.left>=i.left&&a.right<=i.right&&a.top>=i.top&&a.bottom<=i.bottom;
                  })""")
                assert not text_in("body","已知拥堵") and not text_in("body","路况未知")
                assert js("return Array.from(document.querySelectorAll('#body .overview-driving-routes')).every(function(n){return /km/.test(n.textContent)&&/分钟/.test(n.textContent);})")
                print("Initial overview geometry:",js("""return {viewport:[innerWidth,innerHeight],cards:Array.from(document.querySelectorAll('#body .overview-driving-card')).map(n=>n.getBoundingClientRect().toJSON()),maps:Array.from(document.querySelectorAll('#body .overview-driving-map')).map(n=>({rect:n.getBoundingClientRect().toJSON(),heading:n.parentNode.parentNode.querySelector('h2').getBoundingClientRect().toJSON()})),rows:Array.from(document.querySelectorAll('#body .driving-route-row')).map(n=>({text:n.textContent,height:n.clientHeight,scroll:n.scrollHeight,font:getComputedStyle(n).fontSize,numbers:Array.from(n.querySelectorAll('.overview-number-value')).map(x=>getComputedStyle(x).fontSize)}))}"""),flush=True)
                assert js("""return (function(){
                  var cards=document.querySelectorAll('#body .overview-driving-card'),maps=document.querySelectorAll('#body .overview-driving-map'),rows=document.querySelectorAll('#body .driving-route-row');
                  if(cards.length!==2||maps.length!==2||rows.length!==6)return false;
                  var a=cards[0].getBoundingClientRect(),c=cards[1].getBoundingClientRect();
                  return a.left<c.left&&Math.abs(a.top-c.top)<2&&a.right<=c.left+2
                    &&Array.prototype.every.call(maps,function(n){var h=n.parentNode.parentNode.querySelector('h2').getBoundingClientRect();return (innerWidth>=560&&innerHeight>=550?n.getBoundingClientRect().height>=60&&n.getBoundingClientRect().height<=240:Math.abs(n.getBoundingClientRect().height-140)<2)&&n.getBoundingClientRect().top-h.bottom<=4;})
                    &&Array.prototype.every.call(rows,function(n){return n.scrollHeight<=n.clientHeight+2&&parseFloat(getComputedStyle(n).fontSize)>=18;});
                })()""")
                assert js("return document.documentElement.scrollWidth<=window.innerWidth")
                # Real rendered sizes, visible header geometry and reachable navigation.
                readable = """return (function(){
                  var nav=document.getElementById('displayNav'), menu=document.getElementById('settingsMenu');
                  var visible=function(n){return n.getBoundingClientRect().width>0&&n.getBoundingClientRect().height>0;};
                  var rules=[['.overview-link',19],['.driving-route-row',18],['.driving-routes',18],['.driving-foot',16],['.task-row',19]];
                  var compact=innerWidth<=420&&innerHeight<=600;
                  var ok=rules.every(function(r){var nodes=document.querySelectorAll('#body '+r[0]),min=compact&&['.driving-route-row','.driving-foot'].indexOf(r[0])>=0?14:r[1];return (r[0]==='.driving-foot'||nodes.length>0)&&Array.from(nodes).every(function(n){return parseFloat(getComputedStyle(n).fontSize)>=min;});});
                  return nav.querySelectorAll('button').length===1&&visible(document.getElementById('settings'))
                    &&menu.contains(document.getElementById('busMode'))&&!visible(document.getElementById('busMode'))
                    &&ok&&document.documentElement.scrollWidth<=window.innerWidth;
                })()"""
                assert js(readable)
                original_rect=wd("/session/"+sid+"/window/rect")
                wd("/session/"+sid+"/window/rect", {"width":480,"height":640})
                assert js(readable)
                # One boundary per group; no empty timestamp row or duplicate borders.
                assert js("""return (function(){
                  var root=document.getElementById('body'),grid=root.querySelector('.overview-driving-grid'),cards=root.querySelectorAll('.overview-driving-card'),home=root.querySelector('.overview-home'),menu=root.querySelector('.overview-menu'),todo=root.querySelector('.overview-todos');
                  var border=function(n,side){return parseFloat(getComputedStyle(n)['border'+side+'Width']);};
                  return border(grid,'Top')===0&&border(grid,'Bottom')===0&&border(root.querySelector('.overview-driving'),'Top')===1&&border(home,'Top')===1
                    &&Array.from(cards).every(function(n){return border(n,'Bottom')===0;})
                    &&menu&&home.children.length===2&&home.firstElementChild===todo&&border(todo,'Top')===0&&border(menu,'Left')===1
                    &&menu.textContent.indexOf('Fictional dish')>=0&&menu.querySelector('.menu-dishes')
                    &&Array.from(root.querySelectorAll('.overview-bus .note:empty')).every(function(n){return n.getBoundingClientRect().height===0;});
                })()""")
                assert js("""return (function(){
                  var w=document.getElementById('overviewWeather').getBoundingClientRect(),d=document.getElementById('date').getBoundingClientRect(),s=document.getElementById('settings').getBoundingClientRect(),b=document.querySelector('#body .overview-bus').getBoundingClientRect(),c=document.querySelectorAll('#body .overview-driving-card');
                  return w.width>0&&d.width>0&&Math.abs(w.width-d.width)<=2&&Math.abs(w.top-d.top)<=2&&Math.abs(d.right-w.left)<=1&&Math.max(d.bottom,w.bottom)<=b.top+1
                    &&Math.abs(d.right-c[0].getBoundingClientRect().right)<=2&&Math.abs(w.left-c[1].getBoundingClientRect().left)<=2
                    &&Math.abs(d.left-c[0].querySelector('h2').getBoundingClientRect().left)<=1
                    &&Math.abs(w.left+parseFloat(getComputedStyle(document.getElementById('overviewWeather')).borderLeftWidth)+parseFloat(getComputedStyle(document.getElementById('overviewWeather')).paddingLeft)-c[1].querySelector('h2').getBoundingClientRect().left)<=1
                    &&b.width>=document.getElementById('body').getBoundingClientRect().width-2&&c.length===2&&c[0].getBoundingClientRect().right<=c[1].getBoundingClientRect().left+2;
                })()""")
                wait(lambda:js("return !!document.querySelector('#overviewWeather .weather-main')"))
                header_type = """return (function(){
                  var clock=document.querySelector("#date .overview-clock"),day=document.querySelector("#date .overview-day"),temp=document.querySelector("#overviewWeather .weather-main"),summary=document.querySelector("#overviewWeather .weather-summary");
                  if(!clock||!day||!temp||!summary)return false;
                  var same=function(a,b){var x=getComputedStyle(a),y=getComputedStyle(b);return ["fontFamily","fontSize","fontWeight","lineHeight"].every(function(k){return x[k]===y[k];})&&Math.abs(a.getBoundingClientRect().top-b.getBoundingClientRect().top)<=1;};
                  var number=temp.querySelector(".overview-number-value"),large=innerWidth>=560&&innerHeight>=550,medium=innerWidth>=421,split=clock.getAttribute("data-known")==="true"&&temp.getAttribute("data-compact")!=="true"&&number;
                  var primary=split?parseFloat(getComputedStyle(clock).fontSize)>=(large?60:medium?40:28)&&parseFloat(getComputedStyle(number).fontSize)>=(large?64:medium?40:28)&&getComputedStyle(clock).fontFamily===getComputedStyle(temp).fontFamily&&getComputedStyle(clock).lineHeight===getComputedStyle(temp).lineHeight&&Math.abs(clock.getBoundingClientRect().top-temp.getBoundingClientRect().top)<=1&&clock.scrollWidth<=clock.clientWidth+1&&temp.scrollWidth<=temp.clientWidth+1:Math.abs(clock.getBoundingClientRect().top-temp.getBoundingClientRect().top)<=1;
                  return clock.nextElementSibling===day&&primary&&same(day,summary)&&parseFloat(getComputedStyle(clock).fontSize)>parseFloat(getComputedStyle(day).fontSize)&&getComputedStyle(day).fontWeight==="400";
                })()"""
                header_metrics=js("""return (function(){var c=document.querySelector('#date .overview-clock'),d=document.querySelector('#date .overview-day'),t=document.querySelector('#overviewWeather .weather-main'),s=document.querySelector('#overviewWeather .weather-summary'),n=t&&t.querySelector('.overview-number-value');function m(x){var z=getComputedStyle(x),r=x.getBoundingClientRect();return {font:z.fontSize,family:z.fontFamily,weight:z.fontWeight,line:z.lineHeight,rect:{x:r.x,y:r.y,w:r.width,h:r.height},scroll:[x.scrollWidth,x.clientWidth]};}return {viewport:[innerWidth,innerHeight],compact:t&&t.getAttribute('data-compact'),clock:m(c),day:m(d),weather:m(t),number:n&&m(n),summary:m(s)};})()""")
                header_flags=js("""return (function(){var c=document.querySelector('#date .overview-clock'),d=document.querySelector('#date .overview-day'),t=document.querySelector('#overviewWeather .weather-main'),s=document.querySelector('#overviewWeather .weather-summary'),n=t.querySelector('.overview-number-value');var x=getComputedStyle(d),y=getComputedStyle(s);return {known:c.getAttribute('data-known'),next:c.nextElementSibling===d,primary:{clock:parseFloat(getComputedStyle(c).fontSize),number:parseFloat(getComputedStyle(n).fontSize),clockLine:getComputedStyle(c).lineHeight,weatherLine:getComputedStyle(t).lineHeight,top:Math.abs(c.getBoundingClientRect().top-t.getBoundingClientRect().top),clockScroll:c.scrollWidth<=c.clientWidth+1,weatherScroll:t.scrollWidth<=t.clientWidth+1},same:{family:x.fontFamily===y.fontFamily,size:x.fontSize===y.fontSize,weight:x.fontWeight===y.fontWeight,line:x.lineHeight===y.lineHeight,top:Math.abs(d.getBoundingClientRect().top-s.getBoundingClientRect().top)}};})()""")
                print("Overview header metrics:",header_metrics,"checks:",header_flags,flush=True)
                assert js(header_type), {**header_metrics,"checks":header_flags}
                wait(lambda:text_in("body","Fictional future footer task"))
                todo_alignment = """return (function(){
                  var todo=document.querySelector('.overview-todos'),menu=document.querySelector('.overview-menu'),dates=Array.from(todo.querySelectorAll('.task-date')),a=todo.getBoundingClientRect(),b=menu.getBoundingClientRect(),t=todo.firstElementChild.getBoundingClientRect(),m=menu.firstElementChild.getBoundingClientRect(),mid=document.getElementById('overviewWeather').getBoundingClientRect().left;
                  return dates.length>=2&&Math.abs(a.width-b.width)<=2&&Math.abs(a.right-b.left)<=1&&Math.abs(b.left-mid)<=2&&Math.abs(t.top-m.top)<=1&&Math.abs(t.left-a.left)<=1&&Math.abs(m.left-b.left-7)<=1&&todo.firstElementChild.textContent==='待办'&&menu.firstElementChild.textContent==='菜单'&&dates.every(d=>Math.abs(d.getBoundingClientRect().left-t.left)<=1);
                })()"""
                assert js(todo_alignment)
                assert js("""return Array.from(document.querySelectorAll('.overview-menu .menu-meal')).every(function(row){
                  var a=row.querySelector('.menu-meal-label'),b=row.querySelector('.menu-dishes'),x=getComputedStyle(a),y=getComputedStyle(b);
                  var expected=innerWidth>=421?'22px':'19px';
                  return ['fontFamily','fontSize','fontWeight','fontStyle','lineHeight','color','verticalAlign'].every(function(k){return x[k]===y[k];})&&x.fontSize===expected&&x.fontWeight==='400'&&x.whiteSpace==='nowrap';
                })""")
                assert js("""var row=document.querySelector('.overview-todos .task-row'),circle=row&&row.querySelector('.overview-task-circle');return !!circle&&circle.textContent==='○'&&circle.getAttribute('aria-label')==='完成待办'&&row.firstElementChild.contains(circle)&&circle.getBoundingClientRect().right<=row.querySelector('.task-text').getBoundingClientRect().left+1""")
                footer_layout = """return (function(){
                  var d=document.getElementById("date"),w=document.getElementById("overviewWeather"),s=document.getElementById("settings"),content=document.getElementById("displayContent").getBoundingClientRect(),r=s.getBoundingClientRect(),a=d.getBoundingClientRect(),b=w.getBoundingClientRect();
                  return Math.abs(a.width-b.width)<=2&&Math.abs(a.right-b.left)<=1&&Math.abs(a.top-b.top)<=2
                    &&getComputedStyle(d).textAlign==="left"&&getComputedStyle(w).textAlign==="left"
                    &&parseFloat(getComputedStyle(d).paddingLeft)===0&&parseFloat(getComputedStyle(w).paddingLeft)===6
                    &&getComputedStyle(s.querySelector(".settings-text")).display==="none"&&s.querySelector(".settings-icon").getBoundingClientRect().width>=24
                    &&getComputedStyle(document.getElementById("displayContent")).position==="fixed"&&Math.abs(content.top-4)<=1&&Math.abs(content.bottom-(window.innerHeight-4))<=1&&s.getAttribute("aria-label")==="设置"&&r.width>=44&&r.height>=44&&r.top<content.bottom&&Math.abs(r.right-(window.innerWidth-4))<=1&&Math.abs(r.bottom-(window.innerHeight-4))<=1
                    &&s.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
                })()"""
                assert js(footer_layout)
                # Screenshot the real product page at a provisional wide portrait
                # viewport, not an illustration. All fixtures are fictional.
                wd("/session/"+sid+"/goog/cdp/execute", {"cmd":"Emulation.setDeviceMetricsOverride","params":{"width":768,"height":640,"deviceScaleFactor":1,"mobile":False}})
                wait(lambda:js("return innerWidth===768&&innerHeight===640"))
                js("window.dispatchEvent(new Event('resize'))")
                visual=os.environ.get("KHD_VISUAL_OUTPUT")
                # Compare the same DOM with rc.45 and the new spatial allocation.
                # The upper sections grow, driving moves down, and household space shrinks.
                geometry = """return ['#displayHeader','.overview-bus','.overview-driving','.overview-driving-map','.overview-home','#settings'].flatMap(s=>Array.from(document.querySelectorAll(s))).map(n=>{var r=n.getBoundingClientRect();return [r.x,r.y,r.width,r.height];})"""
                js("document.getElementById('overviewKeyTypography').sheet.disabled=true;window.dispatchEvent(new Event('resize'))")
                baseline_geometry=js(geometry)
                if visual:
                    os.makedirs(visual,exist_ok=True)
                    with open(os.path.join(visual,"overview-before-768x640.png"),"wb") as f:
                        f.write(base64.b64decode(wd("/session/"+sid+"/screenshot")))
                js("document.getElementById('overviewKeyTypography').sheet.disabled=false;window.dispatchEvent(new Event('resize'))")
                candidate_geometry=js(geometry)
                assert len(baseline_geometry)==len(candidate_geometry)==7 and candidate_geometry[0][3]>baseline_geometry[0][3] and candidate_geometry[1][3]==168 and candidate_geometry[2][1]>baseline_geometry[2][1] and candidate_geometry[5][3]<baseline_geometry[5][3] and all(abs(old[2]-new[2])<=1 for old,new in zip(baseline_geometry,candidate_geometry)) and all(abs(a-b)<=1 for a,b in zip(baseline_geometry[-1],candidate_geometry[-1])), (baseline_geometry,candidate_geometry)
                assert js("""var t=document.querySelector('#overviewWeather .weather-main'),c=document.querySelector('.overview-clock'),n=document.querySelector('.driving-fast .driving-route-time .overview-number-value'),u=document.querySelector('.driving-fast .driving-route-time .overview-number-unit');return !!t&&!!n&&!!u&&parseFloat(getComputedStyle(c).fontSize)===76&&parseFloat(getComputedStyle(t).fontSize)===48&&parseFloat(getComputedStyle(t.querySelector('.overview-number-value')).fontSize)===64&&parseFloat(getComputedStyle(n).fontSize)>=32&&parseFloat(getComputedStyle(n).fontSize)<=40&&parseFloat(getComputedStyle(u).fontSize)===18&&Array.from(document.querySelectorAll('.driving-route-time')).every(x=>x.scrollWidth<=x.clientWidth+1)&&Array.from(document.querySelectorAll('.driving-route-row:not(.driving-fast) .overview-number-value')).every(x=>parseFloat(getComputedStyle(x).fontSize)===28)""")
                print("Fastest driving font after fit:",js("return parseFloat(getComputedStyle(document.querySelector('.driving-fast .overview-number-value')).fontSize)"),flush=True)
                if visual:
                    os.makedirs(visual,exist_ok=True)
                    with open(os.path.join(visual,"overview-768x640.png"),"wb") as f:
                        f.write(base64.b64decode(wd("/session/"+sid+"/screenshot")))
                metrics=js("""var d=document.querySelector('.overview-driving'),c=document.getElementById('displayContent'),h=document.querySelector('.overview-home'),m=document.querySelector('.overview-driving-map'),img=m.querySelector('img');return {width:innerWidth,height:innerHeight,mapHeight:m.clientHeight,mapWidth:img.getBoundingClientRect().width,cardWidth:m.clientWidth,homeHeight:h.clientHeight,drivingTop:d.getBoundingClientRect().top,drivingHeight:d.clientHeight,contentHeight:c.clientHeight,scrollHeight:c.scrollHeight,clockFont:parseFloat(getComputedStyle(document.querySelector('.overview-clock')).fontSize),homeFont:parseFloat(getComputedStyle(document.querySelector('.overview-home-title')).fontSize),menuFont:parseFloat(getComputedStyle(document.querySelector('.menu-dishes')).fontSize),taskFont:parseFloat(getComputedStyle(document.querySelector('.task-row')).fontSize),dayFont:parseFloat(getComputedStyle(document.querySelector('.task-date')).fontSize)}""")
                print("Fictional visual viewport metrics:",metrics,flush=True)
                assert metrics["clockFont"]==76 and metrics["homeFont"]==24 and metrics["menuFont"]==22 and metrics["taskFont"]==22 and metrics["dayFont"]==20, metrics
                assert metrics["mapHeight"]>=130 and metrics["mapWidth"]/metrics["cardWidth"]>=.60 and metrics["homeHeight"]>=48, metrics
                assert js("""var d=document.querySelector('.overview-driving'),c=document.getElementById('displayContent'),h=document.querySelector('.overview-home');return getComputedStyle(d).overflowY==='visible'&&c.scrollHeight<=c.clientHeight+1&&h.getBoundingClientRect().bottom<=c.getBoundingClientRect().bottom"""),metrics
                # The Kindle is portrait; also capture the larger 600x800 CSS viewport.
                wd("/session/"+sid+"/goog/cdp/execute", {"cmd":"Emulation.setDeviceMetricsOverride","params":{"width":600,"height":800,"deviceScaleFactor":1,"mobile":False}})
                wait(lambda:js("return innerWidth===600&&innerHeight===800"))
                js("window.dispatchEvent(new Event('resize'))")
                portrait=js("""var c=document.getElementById('displayContent'),h=document.querySelector('.overview-home'),m=document.querySelector('.overview-driving-map'),img=m.querySelector('img');return {width:innerWidth,height:innerHeight,clockFont:parseFloat(getComputedStyle(document.querySelector('.overview-clock')).fontSize),homeFont:parseFloat(getComputedStyle(document.querySelector('.overview-home-title')).fontSize),menuFont:parseFloat(getComputedStyle(document.querySelector('.menu-dishes')).fontSize),taskFont:parseFloat(getComputedStyle(document.querySelector('.task-row')).fontSize),mapHeight:m.clientHeight,mapWidth:img.getBoundingClientRect().width,cardWidth:m.clientWidth,homeHeight:h.clientHeight,contentHeight:c.clientHeight,scrollHeight:c.scrollHeight}""")
                print("Fictional portrait viewport metrics:",portrait,flush=True)
                assert portrait["clockFont"]==76 and portrait["homeFont"]==24 and portrait["menuFont"]==22 and portrait["taskFont"]==22, portrait
                assert portrait["mapHeight"]>140 and portrait["mapWidth"]/portrait["cardWidth"]>=.65 and portrait["homeHeight"]>=48 and portrait["scrollHeight"]<=portrait["contentHeight"]+1, portrait
                if visual:
                    with open(os.path.join(visual,"overview-600x800.png"),"wb") as f:
                        f.write(base64.b64decode(wd("/session/"+sid+"/screenshot")))
                wd("/session/"+sid+"/goog/cdp/execute", {"cmd":"Emulation.clearDeviceMetricsOverride","params":{}})
                wd("/session/"+sid+"/window/rect", {"width":320,"height":640})
                assert js(readable)
                assert js(footer_layout)
                small_header_metrics=js("""return (function(){var c=document.querySelector('#date .overview-clock'),d=document.querySelector('#date .overview-day'),t=document.querySelector('#overviewWeather .weather-main'),s=document.querySelector('#overviewWeather .weather-summary'),n=t&&t.querySelector('.overview-number-value');function m(x){var z=getComputedStyle(x),r=x.getBoundingClientRect();return {font:z.fontSize,line:z.lineHeight,top:r.top,height:r.height,scroll:[x.scrollWidth,x.clientWidth],weight:z.fontWeight};}return {viewport:[innerWidth,innerHeight],known:c&&c.getAttribute('data-known'),compact:t&&t.getAttribute('data-compact'),clock:m(c),day:m(d),weather:m(t),number:n&&m(n),summary:m(s),next:c&&c.nextElementSibling===d};})()""")
                print("Compact overview header metrics:",small_header_metrics,flush=True)
                assert js(header_type), small_header_metrics
                assert js(todo_alignment)
                # No whole-page scrolling: each household list scrolls independently.
                fixed_home = """return (function(){
                  var c=document.getElementById('displayContent'),h=document.querySelector('.overview-home'),a=document.querySelector('.overview-todos'),b=document.querySelector('.overview-menu'),d=document.querySelector('.overview-driving'),x=a.querySelector('.overview-home-scroll'),y=b.querySelector('.overview-home-scroll');
                  return getComputedStyle(c).overflowY==='hidden'&&getComputedStyle(d).overflowY==='visible'&&d.scrollHeight<=d.clientHeight+1&&c.scrollHeight<=c.clientHeight+1&&h.getBoundingClientRect().bottom<=c.getBoundingClientRect().bottom&&h.getBoundingClientRect().top>=d.getBoundingClientRect().bottom-1&&Math.abs(a.clientHeight-b.clientHeight)<=1&&x.clientHeight>0&&x.clientHeight===y.clientHeight;
                })()"""
                js("window.dispatchEvent(new Event('resize'))")
                assert js(fixed_home), js("""return {viewport:[innerWidth,innerHeight],driving:document.querySelector('.overview-driving').getBoundingClientRect().toJSON(),home:document.querySelector('.overview-home').getBoundingClientRect().toJSON(),content:[document.getElementById('displayContent').clientHeight,document.getElementById('displayContent').scrollHeight]}""")
                assert js("""var x=document.querySelector('.overview-todos .overview-home-scroll');return x.scrollHeight>x.clientHeight&&x.getAttribute('data-scrolling')==='false'""")
                js("""var x=document.querySelector('.overview-todos .overview-home-scroll');x.scrollTop=x.scrollHeight;x.dispatchEvent(new Event('scroll'));""")
                assert js("""var x=document.querySelector('.overview-todos .overview-home-scroll'),y=document.querySelector('.overview-menu .overview-home-scroll');return x.scrollTop>0&&x.getAttribute('data-scrolling')==='true'&&y.scrollTop===0&&y.getAttribute('data-scrolling')==='false'""")
                wait(lambda:js("return document.querySelector('.overview-todos .overview-home-scroll').getAttribute('data-scrolling')==='false'"))
                assert js(footer_layout)
                assert js(fixed_home)
                assert js("""var x=document.querySelector('.overview-todos .overview-home-scroll'),last=x.querySelector('.task-row:last-child'),s=document.getElementById('settings').getBoundingClientRect();return x.getBoundingClientRect().right<=s.left&&Math.abs(x.scrollHeight-x.clientHeight-x.scrollTop)<=2&&document.querySelector('.overview-menu-last')&&parseFloat(getComputedStyle(document.querySelector('.overview-menu-last')).paddingRight)>=48""")
                js("""document.querySelector('.overview-todos .overview-home-scroll').scrollTop=0""")
                assert js("""var c=document.querySelectorAll('#body .overview-driving-card');return c.length===2&&(innerHeight<=600?Math.abs(c[0].getBoundingClientRect().top-c[1].getBoundingClientRect().top)<=1&&c[0].getBoundingClientRect().right<=c[1].getBoundingClientRect().left+2:c[1].getBoundingClientRect().top>=c[0].getBoundingClientRect().bottom-1)""")
                wd("/session/"+sid+"/window/rect", {"width":original_rect["width"],"height":original_rect["height"]})
                assert js("""var c=document.querySelectorAll('#body .overview-driving-card');return c.length===2&&c[0].getBoundingClientRect().right<=c[1].getBoundingClientRect().left+2""")
                click("settings")
                assert js("return document.getElementById('busMode').getBoundingClientRect().height>=44 && document.getElementById('weatherMode').getBoundingClientRect().height>=44")
                click("returnDisplay")
                home.delete_task(footer_task)
                button("body","另 1 个目的地")
                wait(lambda:js("return document.querySelectorAll('#body .driving-map img').length===3"))
                assert js("return getComputedStyle(document.querySelector('#settings .settings-text')).display!=='none'&&getComputedStyle(document.querySelector('#settings .settings-icon')).display==='none'")
                click("postersMode")
                wait(lambda:text_in("heading","Fictional reminder"))
                click("settings")
                click("tasksManage")
                wait(lambda:text_in("content","新增待办"))
                wait(lambda:js("return document.getElementById(\'returnLink\').getAttribute(\'href\')===\'/display#posters\'"))
                click("returnLink")
                wait(lambda:text_in("heading","Fictional reminder"))
                click("settings")
                click("displayManage")
                wait(lambda:text_in("content","轮播设置"))
                assert text_in("content","显示设置")
                click("returnLink")
                wait(lambda:text_in("heading","Fictional reminder"))
                click("settings")
                click("pause")
                click("returnDisplay")
                assert text_in("pause","开始轮播")
                js("Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))")
                js("Object.defineProperty(document,'hidden',{configurable:true,value:false});document.dispatchEvent(new Event('visibilitychange'))")
                wait(lambda:text_in("heading","Fictional reminder"))
                assert text_in("pause","开始轮播")
                go("/display")
                wait(lambda:text_in("heading","Fictional reminder"))
                assert text_in("pause","开始轮播")
                click("busMode")
                wait(lambda:text_in("body","公交自动更新已关闭"))
                go("/home")
                wait(lambda:text_in("content","新增待办"))
                wait(lambda:js("document.getElementById('tasks').click();return document.getElementById('content').textContent.indexOf('新增待办')>=0"))
                button("content","新增待办")
                js("document.querySelector('#editor input').value='Fictional direct task'")
                button("editor","保存")
                wait(lambda:len(home.view("2026-01-05")["tasks"])==2)
                # Complete a one-off item from the display, cancel first,
                # restore through history, then permanently remove it.
                go("/display#tasks")
                wait(lambda:text_in("body","Fictional direct task"))
                js("window.confirm=function(){return false;}")
                js("var rows=document.querySelectorAll('.task-row');for(var i=0;i<rows.length;i++){if(rows[i].textContent.indexOf('Fictional direct task')>=0)rows[i].querySelector('button').click();}")
                assert len(home.view("2026-01-05")["tasks"])==2
                js("window.confirm=function(){return true;}")
                js("var rows=document.querySelectorAll('.task-row');for(var i=0;i<rows.length;i++){if(rows[i].textContent.indexOf('Fictional direct task')>=0)rows[i].querySelector('button').click();}")
                wait(lambda:len(home.view("2026-01-05")["tasks"])==1)
                wait(lambda:not text_in("body","Fictional direct task"))
                click("settings");click("tasksManage")
                wait(lambda:text_in("content","历史待办"))
                button("content","历史待办")
                wait(lambda:text_in("content","Fictional direct task"))
                js("window.confirm=function(){return true;}")
                button("content","恢复")
                wait(lambda:len(home.view("2026-01-05")["tasks"])==2)
                wait(lambda:text_in("content","暂无历史待办"))
                click("returnLink")
                wait(lambda:text_in("body","Fictional direct task"))
                js("window.confirm=function(){return true;}")
                js("var rows=document.querySelectorAll('.task-row');for(var i=0;i<rows.length;i++){if(rows[i].textContent.indexOf('Fictional direct task')>=0)rows[i].querySelector('button').click();}")
                wait(lambda:len(home.view("2026-01-05")["tasks"])==1)
                click("settings");click("tasksManage")
                wait(lambda:text_in("content","历史待办"))
                button("content","历史待办")
                wait(lambda:text_in("content","Fictional direct task"))
                js("window.confirm=function(){return false;}")
                button("content","彻底删除")
                assert len(home.manage("2026-01-05")["history"])==1
                js("window.confirm=function(){return true;}")
                button("content","彻底删除")
                wait(lambda:home.manage("2026-01-05")["history"]==[])
                wait(lambda:text_in("content","暂无历史待办"))
                assert len(home.manage("2026-01-05")["tasks"])==1
                # Upcoming tasks are grouped in the real narrow display; only
                # due items can be completed, and linked posters remain due-only.
                old=home.add_task("Fictional overdue","2026-01-03")
                upcoming=home.add_task("Fictional future","2026-01-06")
                same=home.add_task("Fictional same day","2026-01-06")
                repeated=home.add_task("Fictional recurring","2026-01-05","daily")
                home.complete(repeated,"2026-01-05")
                far=home.add_task("Fictional far "+("long title "*12),"2030-01-01")
                go("/display#tasks")
                wait(lambda:text_in("body","Fictional future"))
                assert js("return document.querySelectorAll('.task-date').length===4 && document.querySelectorAll('.task-complete').length===2")
                assert js("return document.querySelectorAll('.task-date-tag').length===2 && document.querySelector('.task-overdue').textContent==='逾期'")
                assert js("return Array.from(document.querySelectorAll('.task-row')).filter(n=>n.textContent.indexOf('Fictional future')>=0||n.textContent.indexOf('Fictional recurring')>=0).every(n=>!n.querySelector('button'))")
                assert js("return document.documentElement.scrollWidth<=window.innerWidth")
                for key in (old,upcoming,same,repeated,far):
                    home.delete_task(key)
                go("/bus")
                wait(lambda:js("return document.getElementById('dashboard').className!=='hidden'"))
                assert js("return document.getElementById('settings').className!=='hidden'")
                # Exercise the actual schedule select, POST, readback, re-entry
                # and durable restore, with no scheduler or upstream traffic.
                runtime.web_settings = True
                click("scheduleSettings")
                wait(lambda:text_in("scheduleStored","关闭"))
                js("document.getElementById('scheduleEnabled').value='1'")
                click("scheduleSave")
                wait(lambda:text_in("scheduleMessage","至少"))
                assert not bus.gate.enabled
                click("scheduleAdd")
                js("var r=document.querySelector('#scheduleRows .schedule-row');r.querySelector('input[type=checkbox]').checked=true;var t=r.querySelectorAll('select');t[0].value='23';t[1].value='07';t[2].value='24';t[2].dispatchEvent(new Event('change'))")
                click("scheduleSave")
                wait(lambda:text_in("scheduleMessage","已保存并确认"))
                assert bus.gate.enabled and not runtime.active()
                assert runtime.schedule_view()["windows"] == [{"days":[0],"start":1387,"end":1440}]
                assert js("return document.getElementById('scheduleEnabled').value==='1' && document.getElementById('scheduleConfig').className!=='hidden'")
                assert text_in("scheduleStored","开启")
                restored=Runtime(BusService(directory,enabled=False),web_settings=True,clock=lambda:now)
                assert restored.schedule_view()["enabled"] is True
                go("/bus")
                wait(lambda:js("return document.getElementById('dashboard').className!=='hidden'"))
                click("scheduleSettings")
                wait(lambda:text_in("scheduleStored","开启"))
                assert js("return document.getElementById('scheduleEnabled').value==='1'")
                assert js("var r=document.querySelector('#scheduleRows .schedule-row');return r.querySelectorAll('input[type=text]').length===0 && Array.from(r.querySelectorAll('select')).map(x=>x.value).join(':')==='23:07:24:00'")
                js("document.getElementById('scheduleEnabled').value='0'")
                click("scheduleSave")
                wait(lambda:text_in("scheduleMessage","已保存并确认"))
                assert not bus.gate.enabled
                assert text_in("scheduleStored","关闭")
                click("scheduleCancel")
                print("Real Chromium schedule enable/save/readback/reopen/disable and durable restore PASS")
                go("/auto")
                wait(lambda:text_in("modeStatus","自动分时"))
                wait(lambda:text_in("heading","待办清单"))
                click("busMode")
                wait(lambda:text_in("body","公交自动更新已关闭"))
                assert text_in("modeStatus","手动显示")
                click("settings")
                click("autoMode")
                wait(lambda:text_in("heading","待办清单"))
                assert text_in("modeStatus","自动分时")
                click("settings")
                click("manageLink")
                wait(lambda:js("var n=document.getElementById(\'dashboard\');return !!n&&n.className!==\'hidden\'"))
                assert js("return document.getElementById(\'returnLink\').getAttribute(\'href\')===\'/auto\'")
                click("returnLink")
                wait(lambda:js("return location.pathname===\'/auto\'"))
                wait(lambda:text_in("heading","待办清单"))
                assert text_in("modeStatus","自动分时")
                # Exercise actual HTML select elements with a fictional upstream.
                from dashboard.runtime import Window
                from datetime import timedelta
                bus.set_enabled(True)
                runtime.windows=(Window(tuple(range(7)),0,1440),)
                stamp=datetime.now(timezone.utc)-timedelta(seconds=10)
                bus.clock=bus.gate.clock=lambda:stamp
                forward={"lineId":"fiction-a","lineName":"Example bus","upDown":0,
                         "startStopName":"A","endStopName":"C"}
                reverse={"lineId":"fiction-b","lineName":"Example bus","upDown":1,
                         "startStopName":"C","endStopName":"A"}
                calls=[]
                def provider(path,body,city):
                    calls.append((path,body))
                    if path.endswith("querytrafficline"):
                        return {"errCode":0,"data":{"trafficStop":[{"stopLineInfo":[forward,reverse]}]}}
                    if path.endswith("querybusline"):
                        assert body["lineId"]=="fiction-b" and body["direction"]=="1"
                        return {"errCode":0,"data":{"busLine":{**reverse,"stop":[
                            {"stopId":n,"stopName":n,"upDown":1} for n in "CBA"]}}}
                    return {"errCode":0,"data":{"stopArriveInfo":{"currentBusArriveTime":"4","nextBusArriveTime":"9"}}}
                bus.gate.request=provider
                go("/bus")
                wait(lambda:js("return document.getElementById('dashboard').className!=='hidden'"))
                click("settings")
                js("document.getElementById('keyword').value='Example bus'")
                click("search")
                wait(lambda:js("return document.getElementById('route').options.length===2"))
                assert js("return document.getElementById('route').options[1].textContent==='Example bus' && document.getElementById('directionStep').className==='hidden'")
                js("var e=document.getElementById('route');e.value='0';e.dispatchEvent(new Event('change'))")
                assert js("return document.getElementById('directionStep').className!== 'hidden'")
                js("var e=document.getElementById('direction');e.value='1';e.dispatchEvent(new Event('change'))")
                stamp+=timedelta(seconds=3)
                click("detail")
                wait(lambda:js("return document.getElementById('stations').className!=='hidden'"))
                assert js("return document.getElementById('board').options[0].textContent.indexOf('C')>=0")
                click("save")
                wait(lambda:bus.trip is not None)
                assert bus.trip.line.direction=="1" and bus.trip.line.line_id=="fiction-b"
                # Use a current timestamp for realistic relative-age rendering.
                stamp+=timedelta(seconds=3)
                bus.tick()
                wait(lambda:js("return document.getElementById('config').className==='hidden'"))
                click("refresh")
                wait(lambda:text_in("vehicles","4 分钟"))
                wait(lambda:text_in("updated","秒前刷新"))
                assert len(calls)==3
                # Real geometry: both slots share the same columns and the first is larger.
                layout = """return (function(){
                  var slots=document.querySelectorAll('.bus-slot');
                  if(slots.length!==2)return false;
                  var a=slots[0].querySelector('.eta'),b=slots[1].querySelector('.eta');
                  var x=slots[0].querySelector('.bus-time'),y=slots[1].querySelector('.bus-time');
                  return Math.abs(a.getBoundingClientRect().left-b.getBoundingClientRect().left)<2
                    && Math.abs(x.getBoundingClientRect().left-y.getBoundingClientRect().left)<2
                    && x.getBoundingClientRect().left>a.getBoundingClientRect().left+50
                    && parseFloat(getComputedStyle(a).fontSize)>parseFloat(getComputedStyle(b).fontSize)
                    && slots[1].getBoundingClientRect().height<slots[0].getBoundingClientRect().height
                    && parseFloat(getComputedStyle(slots[1].querySelector(".bus-time")).fontSize)<parseFloat(getComputedStyle(slots[0].querySelector(".bus-time")).fontSize)
                    && document.documentElement.scrollWidth<=window.innerWidth;
                })()"""
                assert js(layout)
                go("/display")
                wait(lambda:text_in("heading","待办清单"))
                click("busMode")
                wait(lambda:text_in("body","4 分钟"))
                wait(lambda:text_in("body","数据更新于"))
                assert len(calls)==3
                assert js(layout)
                # Compare actual overview geometry using only cached fictional responses.
                from dataclasses import replace
                live_snapshot=bus.poller.last
                wd("/session/"+sid+"/window/rect", {"width":480,"height":640})
                def overview_bus_geometry(expected):
                    click("busMode")
                    click("overviewMode")
                    wait(lambda:js("return document.querySelectorAll('#body .overview-bus-slot').length===2 && !!document.querySelector('#body .overview-bus-status') && !!document.querySelector('#body .overview-driving-card') && document.querySelector('#body .overview-bus').textContent.indexOf(arguments[0])>=0", [expected]))
                    assert js("""return (function(){
                      var b=document.querySelector('.overview-bus'),rows=Array.from(b.children).filter(n=>getComputedStyle(n).display!=='none'),end=b.getBoundingClientRect().bottom;
                      var name=b.querySelector('.overview-bus-name'),direction=b.querySelector('.overview-bus-direction'),header=b.querySelector('.overview-link');
                      var nr=name.getBoundingClientRect(),dr=direction.getBoundingClientRect();
                      var inline=name.parentNode===header&&direction.parentNode===header&&name.nextElementSibling===direction&&direction.textContent.indexOf(' → ')>=0&&dr.left>=nr.right-1&&Math.abs(dr.top-nr.top)<5&&parseFloat(getComputedStyle(name).fontSize)>parseFloat(getComputedStyle(direction).fontSize)&&getComputedStyle(direction).fontWeight==='400';
                      var empty=Array.from(b.querySelectorAll('.overview-bus-direction:empty,.overview-bus-status:empty,.overview-bus-eta:empty,.overview-bus-time:empty,.overview-bus-details:empty'));
                      var adjacent=rows.every((n,i)=>i===0||Math.abs(n.getBoundingClientRect().top-rows[i-1].getBoundingClientRect().bottom)<=1);
                      var slots=Array.from(b.querySelectorAll('.overview-bus-slot'));
                      var compact=slots.every(n=>{var lines=Array.from(n.querySelectorAll('.overview-bus-eta,.overview-bus-time,.overview-bus-details')).filter(x=>getComputedStyle(x).display!=='none');return lines.every((x,i)=>i===0||Math.abs(x.getBoundingClientRect().top-lines[i-1].getBoundingClientRect().bottom)<=1);});
                      return inline&&adjacent&&compact&&empty.every(n=>n.getBoundingClientRect().height===0)&&rows.every(n=>n.getBoundingClientRect().bottom<=end);
                    })()""")
                    return js("""var b=document.querySelector('.overview-bus'),d=document.querySelector('.overview-driving');return [b.getBoundingClientRect().height,d.getBoundingClientRect().top-b.getBoundingClientRect().top,parseFloat(getComputedStyle(b).marginTop)]""")
                for width in (480,320):
                    wd("/session/"+sid+"/window/rect", {"width":width,"height":640})
                    bus.poller.last=live_snapshot
                    baseline=overview_bus_geometry("预计")
                    assert baseline==([156,156,10] if width==480 else ([144,144,10] if js("return innerHeight<=520") else [200,200,10]))
                    for state,expected in [(replace(live_snapshot,vehicles=live_snapshot.vehicles[:1],scheduled_departures=1,departure_plans=({"time":"23:59","imminent":False},)),"计划"),(replace(live_snapshot,vehicles=(),scheduled_departures=0,departure_plans=()),"暂无车辆"),(replace(live_snapshot,status="stale"),"数据未更新"),(replace(live_snapshot,status="expired",vehicles=(),departure_plans=()),"数据已过期")]:
                        bus.poller.last=state
                        assert overview_bus_geometry(expected)==baseline
                # Wide Kindle profile: active and stale numeric labels both fit
                # inside the fixed bus budget; the first number dominates the next.
                wd("/session/"+sid+"/goog/cdp/execute", {"cmd":"Emulation.setDeviceMetricsOverride","params":{"width":768,"height":640,"deviceScaleFactor":1,"mobile":False}})
                bus.poller.last=live_snapshot
                assert overview_bus_geometry("预计")==[168,168,10]
                bus_type_metrics="""return Array.from(document.querySelectorAll('.overview-bus-eta')).map(x=>({text:x.textContent,font:parseFloat(getComputedStyle(x.querySelector('.overview-number-value')||x).fontSize),numbers:x.querySelectorAll('.overview-number-value').length,scroll:[x.scrollWidth,x.scrollHeight],box:[x.clientWidth,x.clientHeight]}))"""
                values=js(bus_type_metrics)
                assert len(values)==2 and [v["font"] for v in values]==[72,60] and all(v["numbers"]==1 and all(s<=b+1 for s,b in zip(v["scroll"],v["box"])) for v in values), values
                bus.poller.last=replace(live_snapshot,status="stale")
                assert overview_bus_geometry("数据未更新")==[168,168,10]
                stale_values=js(bus_type_metrics)
                assert [v["font"] for v in stale_values]==[32,28] and all(all(s<=b+1 for s,b in zip(v["scroll"],v["box"])) for v in stale_values), stale_values
                # Exact KPW2 browser viewport (758x897 CSS px), with fictional values
                # shaped like the user's screenshot. Never upload the user's photo/data.
                wd("/session/"+sid+"/goog/cdp/execute", {"cmd":"Emulation.setDeviceMetricsOverride","params":{"width":758,"height":897,"deviceScaleFactor":1,"mobile":False}})
                wait(lambda:js("return innerWidth===758&&innerHeight===897"))
                js("window.dispatchEvent(new Event('resize'))")
                bus.poller.last=replace(live_snapshot,status="stale",
                    vehicles=tuple(replace(v,eta_min=12) for v in live_snapshot.vehicles))
                assert overview_bus_geometry("数据未更新")==[168,168,10]
                kpw2_layout="""return (function(){
                  var w=document.querySelector('#overviewWeather .weather-main'),date=document.querySelector('#date .overview-clock');
                  var t=w&&w.querySelector('.overview-weather-temperature'),v=t&&t.querySelector('.overview-weather-value');
                  var degree=t&&t.querySelector('.overview-weather-degree'),condition=w&&w.querySelector('.overview-weather-condition');
                  var wr=w&&w.getBoundingClientRect(),tr=t&&t.getBoundingClientRect(),cr=condition&&condition.getBoundingClientRect();
                  var slots=document.querySelectorAll('.overview-bus-slot'),eta=slots[0]&&slots[0].querySelector('.overview-bus-eta');
                  var value=eta&&eta.querySelector('.overview-number-value'),unit=eta&&eta.querySelector('.overview-number-unit');
                  var cards=document.querySelectorAll('.overview-driving-card'),short=cards[0]&&cards[0].querySelector('.driving-fast .driving-route-time');
                  var long=cards[1]&&cards[1].querySelector('.driving-fast .driving-route-time');
                  var shortValue=short&&short.querySelector('.overview-number-value'),longValue=long&&long.querySelector('.overview-number-value');
                  var c=document.getElementById('displayContent'),home=document.querySelector('.overview-home'),driving=document.querySelector('.overview-driving');
                  return !!w&&!!v&&!!degree&&!!condition&&!!eta&&!!value&&!!unit&&!!short&&!!long
                    &&v.textContent==='22'&&degree.textContent==='°'&&condition.textContent==='晴'
                    &&w.getAttribute('aria-label')==='22°　晴'
                    &&parseFloat(getComputedStyle(v).fontSize)===64
                    &&parseFloat(getComputedStyle(degree).fontSize)===24
                    &&parseFloat(getComputedStyle(condition).fontSize)===24
                    &&w.scrollWidth<=w.clientWidth+1&&condition.getBoundingClientRect().right<=wr.right+1
                    &&Math.abs(tr.top-cr.top)<=1&&Math.abs(tr.bottom-cr.bottom)<=1
                    &&Math.abs(wr.top-date.getBoundingClientRect().top)<=2
                    &&[v,degree,condition].every(function(x){var r=x.getBoundingClientRect();return r.top>=wr.top-1&&r.bottom<=wr.bottom+1&&r.left>=wr.left-1&&r.right<=wr.right+1;})
                    &&eta.textContent.indexOf('12')>=0&&parseFloat(getComputedStyle(value).fontSize)===36
                    &&parseFloat(getComputedStyle(unit).fontSize)===24&&eta.clientHeight===42
                    &&eta.scrollWidth<=eta.clientWidth+1&&eta.scrollHeight<=eta.clientHeight+1
                    &&short.textContent.indexOf('43分钟')>=0&&long.textContent.indexOf('1小时5分钟')>=0
                    &&parseFloat(getComputedStyle(shortValue).fontSize)>=44
                    &&parseFloat(getComputedStyle(longValue).fontSize)>=38
                    &&short.scrollWidth<=short.clientWidth+1&&long.scrollWidth<=long.clientWidth+1
                    &&Array.from(document.querySelectorAll('.driving-route-row')).every(function(n){return n.scrollHeight<=n.clientHeight+2;})
                    &&c.scrollHeight<=c.clientHeight+1&&driving.scrollHeight<=driving.clientHeight+1
                    &&home.clientHeight>=52&&home.getBoundingClientRect().bottom<=c.getBoundingClientRect().bottom+1
                    &&Array.from(document.querySelectorAll('.overview-driving-map')).every(function(m){return m.clientHeight>=220&&m.querySelector('img').getBoundingClientRect().width>=m.clientWidth*.95;});
                })()"""
                assert js(kpw2_layout), js("""return {viewport:[innerWidth,innerHeight],weather:document.querySelector('#overviewWeather .weather-main').getBoundingClientRect().toJSON(),bus:document.querySelector('.overview-bus').getBoundingClientRect().toJSON(),driving:document.querySelector('.overview-driving').getBoundingClientRect().toJSON(),home:document.querySelector('.overview-home').getBoundingClientRect().toJSON(),routes:Array.from(document.querySelectorAll('.driving-fast .driving-route-time')).map(function(n){return {text:n.textContent,font:getComputedStyle(n.querySelector('.overview-number-value')).fontSize,box:n.getBoundingClientRect().toJSON(),scroll:[n.scrollWidth,n.clientWidth]};})}""")
                if visual:
                    os.makedirs(visual,exist_ok=True)
                    with open(os.path.join(visual,"overview-kpw2-758x897.png"),"wb") as f:
                        f.write(base64.b64decode(wd("/session/"+sid+"/screenshot")))
                # The imminent-arrival state gets the same readable primary scale.
                bus.poller.last=replace(live_snapshot,
                    vehicles=(replace(live_snapshot.vehicles[0],eta_min=1),)+live_snapshot.vehicles[1:])
                assert overview_bus_geometry("即将到站")==[168,168,10]
                assert js("""var e=document.querySelector('.overview-bus-slot:first-child .overview-bus-eta');return e.className.indexOf('overview-bus-state')>=0&&e.textContent==='即将到站'&&parseFloat(getComputedStyle(e).fontSize)===36&&e.scrollWidth<=e.clientWidth+1""")
                bus.poller.last=live_snapshot
                assert overview_bus_geometry("预计")==[168,168,10]
                assert js("""return Array.from(document.querySelectorAll('.overview-bus-eta,.overview-bus-time,.overview-bus-details,.overview-bus-status')).filter(n=>n.clientHeight>0).every(n=>n.scrollHeight<=n.clientHeight+1&&n.scrollWidth<=n.clientWidth+1)"""),js(bus_type_metrics)
                if visual:
                    with open(os.path.join(visual,"overview-kpw2-live.png"),"wb") as f:
                        f.write(base64.b64decode(wd("/session/"+sid+"/screenshot")))
                wd("/session/"+sid+"/goog/cdp/execute", {"cmd":"Emulation.clearDeviceMetricsOverride","params":{}})
                wd("/session/"+sid+"/window/rect", {"width":320,"height":640})
                wait(lambda:js("return innerWidth===320 && innerHeight<800"))
                # Exercise the real text-measurement path with fictional long names.
                # Keep a single title line; only station text shrinks, and grows again
                # on widening the viewport. Extreme length is clipped with an ellipsis.
                # With real CJK fonts, the former 18-character fixture can exceed
                # the available width even at the 10px minimum. Use a moderately
                # long fixture for the shrink-to-fit case; the separate extreme
                # fixture below still tests clipping at the minimum size.
                js("""var d=document.querySelector('.overview-bus-direction');d.textContent=' · 虚构甲站点名称 → 虚构乙站点名称';window.dispatchEvent(new Event('resize'));""")
                fit_heading = """return (function(){
                  var b=document.querySelector('.overview-bus'),h=b.querySelector('.overview-link'),n=h.querySelector('.overview-bus-name'),d=h.querySelector('.overview-bus-direction');
                  var a=n.getBoundingClientRect(),c=d.getBoundingClientRect(),r=h.getBoundingClientRect();
                  return parseFloat(getComputedStyle(n).fontSize)===19&&getComputedStyle(h).whiteSpace==='nowrap'&&r.height===26&&c.left>=a.right-1&&c.right<=r.right+1&&Math.abs(a.top-c.top)<8&&d.scrollWidth<=d.clientWidth+1&&parseFloat(getComputedStyle(d).fontSize)<17&&parseFloat(getComputedStyle(d).fontSize)>=10;
                })()"""
                heading_metrics="""return (function(){var d=document.querySelector('.overview-bus-direction'),n=document.querySelector('.overview-bus-name'),h=d.parentNode;return {viewport:[innerWidth,innerHeight],text:d.textContent,font:getComputedStyle(d).fontSize,nameFont:getComputedStyle(n).fontSize,scroll:[d.scrollWidth,d.clientWidth],direction:d.getBoundingClientRect().toJSON(),name:n.getBoundingClientRect().toJSON(),heading:h.getBoundingClientRect().toJSON()};})()"""
                try:
                    wait(lambda:js(fit_heading))
                except AssertionError:
                    raise AssertionError(js(heading_metrics))
                wd("/session/"+sid+"/window/rect", {"width":600,"height":800})
                wait(lambda:js("return parseFloat(getComputedStyle(document.querySelector('.overview-bus-direction')).fontSize)===(innerWidth>=560&&innerHeight>=550?20:17)"))
                wd("/session/"+sid+"/window/rect", {"width":320,"height":640})
                wait(lambda:js(fit_heading))
                js("""var d=document.querySelector('.overview-bus-direction');d.textContent=' · '+('虚构站名'.repeat(50))+' → 终点';window.dispatchEvent(new Event('resize'));""")
                assert js("""var d=document.querySelector('.overview-bus-direction'),h=d.parentNode;return parseFloat(getComputedStyle(d).fontSize)===10&&d.scrollWidth>d.clientWidth&&getComputedStyle(d).textOverflow==='ellipsis'&&h.getBoundingClientRect().height===26&&d.getBoundingClientRect().right<=h.getBoundingClientRect().right+1""")
                bus.poller.last=live_snapshot
                wd("/session/"+sid+"/window/rect", {"width":480,"height":640})
                # Use the existing cache, not a new upstream request.
                bus.poller.last=replace(bus.poller.last, vehicles=bus.poller.last.vehicles[:1],
                                        scheduled_departures=1, departure_plans=({"time":"23:59","imminent":False},))
                go("/bus")
                wait(lambda:text_in("vehicles","首站计划发车"))
                assert js(layout)
                assert len(calls)==3
                # Desktop workbench: all modules retain the same live, interactive preview.
                wd("/session/"+sid+"/window/rect", {"width":1440,"height":1000})
                go_admin = lambda path: wd("/session/"+sid+"/url", {"url":"http://127.0.0.1:"+str(server.server_port)+path})
                go_admin("/admin")
                wait(lambda:js("return !!document.querySelector('.admin-module-grid') && !!document.getElementById('previewFrame')"))
                assert js("return document.querySelectorAll('.admin-module-card').length===5")
                assert js("""return (function(){
                  var b=document.querySelector('.admin-brand strong'),r=document.createRange();r.selectNodeContents(b);
                  return r.getClientRects().length===1
                    && b.getBoundingClientRect().right<=document.querySelector('.admin-sidebar').getBoundingClientRect().right
                    && document.querySelectorAll('.admin-status-cell .admin-muted').length===3
                    && !document.querySelector('.admin-info')
                    && !Array.from(document.querySelectorAll('.admin-nav a')).some(a=>a.textContent.includes('显示设置'))
                    && Array.prototype.every.call(document.querySelectorAll('.admin-module-card'),function(a){return a.tagName==='A'&&a.getBoundingClientRect().height<125&&!!a.getAttribute('href');})
                    && !!document.querySelector('.admin-preview-panel');
                })()""")
                assert js("return document.querySelectorAll('.admin-nav a[aria-current=page]').length===1 && document.documentElement.scrollWidth<=window.innerWidth")
                # Old route is retained only as a redirect into poster management.
                go_admin("/admin/display")
                wait(lambda:js("return location.pathname==='/admin/family' && location.hash==='#posters'"))
                go_admin("/admin/family")
                wait(lambda:js("return !!document.querySelector('.admin-preview-panel') && document.getElementById('previewFrame').contentWindow.document.getElementById('heading').textContent==='待办清单'"))
                assert js("""return (function(){
                  var f=document.getElementById('previewFrame');
                  return document.getElementById('previewMode').value==='follow'
                    && f.contentWindow.innerWidth===758 && f.contentWindow.innerHeight===897
                    && !!f.contentDocument.querySelector('.task-complete')
                    && getComputedStyle(document.querySelector('.admin-preview-panel')).position==='sticky'
                    && getComputedStyle(document.getElementById('displaySettings')).display==='none';
                })()""")
                # Module-owned settings: poster rotation and menu display range are in their own tabs.
                click("posters")
                wait(lambda:js("return document.getElementById('previewFrame').getAttribute('src')==='/preview#posters'"))
                for _ in range(80):
                    state=js("var f=document.getElementById('previewFrame');return {src:f.getAttribute('src'),mode:document.getElementById('previewMode').value,hash:f.contentWindow.location.hash,heading:f.contentDocument.getElementById('heading')&&f.contentDocument.getElementById('heading').textContent,body:f.contentDocument.getElementById('body').textContent.slice(0,240)}")
                    if state.get("heading")=="Fictional reminder":break
                    time.sleep(.15)
                else:
                    raise AssertionError("Poster preview did not follow module: "+str(state))
                button("content","轮播设置")
                assert text_in("editor","每页停留")
                button("editor","保存")
                wait(lambda:text_in("content","轮播：开启"))
                click("menus")
                wait(lambda:js("return document.getElementById('previewFrame').contentWindow.document.getElementById('heading').textContent==='本周菜单'"))
                button("content","菜单展示范围")
                assert text_in("editor","展示方式")
                button("editor","取消")
                # The Kindle settings button really opens the in-frame settings UI.
                js("document.getElementById('previewFrame').contentWindow.document.getElementById('settings').click()")
                assert js("return document.getElementById('previewFrame').contentWindow.document.getElementById('settingsPanel').className!=='hidden'")
                js("document.getElementById('previewFrame').contentWindow.document.getElementById('returnDisplay').click()")
                assert js("return document.getElementById('previewFrame').contentWindow.document.getElementById('settingsPanel').className==='hidden'")
                # Manual preview lock survives left-side module changes; follow restores linkage.
                js("var m=document.getElementById('previewMode');m.value='bus';m.onchange()")
                for _ in range(80):
                    state=js("var f=document.getElementById('previewFrame');return {src:f.getAttribute('src'),mode:document.getElementById('previewMode').value,hash:f.contentWindow.location.hash,busMode:f.contentDocument.getElementById('busMode').className,heading:f.contentDocument.getElementById('heading')&&f.contentDocument.getElementById('heading').textContent,body:f.contentDocument.getElementById('body').textContent.slice(0,240)}")
                    if state.get("hash")=="#bus" and state.get("busMode")=="selected":break
                    time.sleep(.15)
                else:
                    raise AssertionError("Manual preview lock did not switch to bus: "+str(state))
                click("tasks")
                assert js("return document.getElementById('previewMode').value==='bus' && document.getElementById('previewFrame').contentWindow.location.hash==='#bus' && document.getElementById('previewFrame').contentWindow.document.getElementById('busMode').className==='selected'")
                js("var m=document.getElementById('previewMode');m.value='follow';m.onchange()")
                wait(lambda:js("return document.getElementById('previewFrame').contentWindow.document.getElementById('heading').textContent==='待办清单'"))
                # KPW2 hardware geometry: 758x1024 screen, 758x897 browser viewport,
                # 127px combined native chrome, four 4px page-content margins.
                kpw2_geometry="""return (function(){
                  var f=document.getElementById('previewFrame'),s=document.getElementById('previewScreen'),d=document.getElementById('previewDevice'),bar=document.getElementById('previewNativeToolbar');
                  var status=bar.querySelector('.admin-preview-native-status'),row=bar.querySelector('.admin-preview-native-toolbar'),r=f.getBoundingClientRect();
                  var p=212/25.4,expectedW=Math.round(117*p),expectedH=Math.round(169*p);
                  var expectedSide=Math.round((117-(758/212*25.4))/2*p),expectedTop=Math.round(19*p);
                  return f.contentWindow.innerWidth===758&&f.contentWindow.innerHeight===897
                    && s.clientWidth===758&&s.clientHeight===1024
                    && bar.offsetHeight===127&&status.offsetHeight===32&&row.offsetHeight===95
                    && row.querySelectorAll('.admin-preview-native-key').length===5
                    && !!row.querySelector('.admin-preview-native-address')
                    && f.style.left==='0px'&&f.style.top==='127px'&&f.style.width==='758px'&&f.style.height==='897px'
                    && Math.abs(r.left-s.getBoundingClientRect().left)<1
                    && Math.abs(r.top-s.getBoundingClientRect().top-127*(s.getBoundingClientRect().width/758))<1
                    && d.style.width===expectedW+'px'&&d.style.height===expectedH+'px'
                    && s.style.left===expectedSide+'px'&&s.style.top===expectedTop+'px'
                    && f.contentWindow.getComputedStyle(f.contentDocument.body).padding==='4px'
                    && document.getElementById('previewDimensions').textContent.indexOf('758 × 897')>=0;
                })()"""
                assert js(kpw2_geometry)
                wait(lambda:js("var c=document.getElementById('previewFrame').contentDocument.getElementById('displayContent');return c&&c.scrollHeight<=c.clientHeight+1"))
                if visual:
                    with open(os.path.join(visual,"overview-admin-kpw2.png"),"wb") as f:
                        f.write(base64.b64decode(wd("/session/"+sid+"/screenshot")))
                # Raw webpage mode removes only the native chrome and physical bezel.
                click("previewAppearance")
                assert js("var f=document.getElementById('previewFrame');return f.contentWindow.innerWidth===758&&f.contentWindow.innerHeight===1024&&document.getElementById('previewNativeToolbar').style.display==='none'&&f.style.top==='0px'&&f.style.height==='1024px'&& !document.getElementById('previewDevice').classList.contains('device-bezel')")
                click("previewAppearance")
                assert js(kpw2_geometry)
                click("previewOne")
                assert js("return document.getElementById('previewDevice').style.transform==='scale(1)'&&document.getElementById('previewOne').getAttribute('aria-pressed')==='true'")
                click("previewFit")
                assert js("return document.getElementById('previewFit').getAttribute('aria-pressed')==='true'")
                click("previewDefaults")
                assert js("return document.getElementById('previewMode').value==='follow'&&document.getElementById('previewFit').getAttribute('aria-pressed')==='true'&&document.getElementById('previewDevice').classList.contains('device-bezel')&&document.getElementById('previewFrame').contentWindow.innerWidth===758&&document.getElementById('previewFrame').contentWindow.innerHeight===897")
                # Module routes all keep the same persistent preview and select their matching display.
                go_admin("/admin/weather")
                wait(lambda:text_in("weatherSettingStatus","已读取"))
                assert js("return !!document.querySelector('.admin-list-pane #weatherLocations') && document.querySelector('.admin-nav a[aria-current=page]').textContent==='天气设置'")
                go_admin("/admin/driving")
                wait(lambda:text_in("drivingSettingStatus","已读取"))
                assert js("return !!document.querySelector('.admin-list-pane #drivingLocations') && document.querySelectorAll('#drivingGroups > section:not(.hidden)').length===1")
                go_admin("/admin/family")
                wait(lambda:text_in("content","新增待办"))
                assert js("return !!document.querySelector('.admin-family-content #content') && getComputedStyle(document.getElementById('displaySettings')).display==='none'")
                js("document.getElementById('displaySettings').click()")
                assert text_in("content","新增待办")
                go_admin("/admin/bus")
                wait(lambda:js("return document.getElementById('dashboard').className!=='hidden'"))
                assert js("return document.getElementById('scheduleSettings').textContent==='更新时间设置'")
                click("settings")
                assert js("return document.getElementById('config').className!=='hidden'")
                click("cancel")
                assert len(calls)==3
                print("Desktop admin shell, exact CSS viewport preview, same renderer, read-only navigation and module editors PASS")
                print("Real Chromium bus selection PASS: one route, explicit direction, verified stations, relative age, local reads.")
                print("Real Chromium automatic entry PASS: direct startup, manual override, resume automatic")
                print("Real Chromium direct access PASS: display, management without login, bus settings")
                print("Real Chromium PASS: create task, persisted content, linked poster, menu, saved rotation, single-session module switch and logout")
            finally:
                if sid:
                    try:
                        wd("/session/"+sid, method="DELETE")
                    except Exception:
                        pass
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                server.shutdown()
                thread.join(timeout=3)


if __name__=="__main__":
    main()
