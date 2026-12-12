local STRIP_NAMES = { left = "monitor_0", right = "monitor_1", top = "monitor_2" }
local IS_STRIP = { monitor_0 = true, monitor_1 = true, monitor_2 = true }

local mon, mainMonName = nil, nil
local bestArea = -1
for _, name in ipairs(peripheral.getNames()) do
    if peripheral.getType(name) == "monitor" and not IS_STRIP[name] then
        local m = peripheral.wrap(name)
        if m then
            m.setTextScale(1)
            local mw, mh = m.getSize()
            if mw * mh > bestArea then
                bestArea = mw * mh
                mon = m
                mainMonName = name
            end
        end
    end
end
if not mon then
    print("Error: Main monitor not found!")
    return
end

local strips = {}
for side, pName in pairs(STRIP_NAMES) do
    if peripheral.isPresent(pName) and peripheral.getType(pName) == "monitor" then
        strips[side] = peripheral.wrap(pName)
    end
end

local LED_MODE = "AMBILIGHT"
local AUDIO_VOLUME = 3.0
local AUDIO_PROTOCOL = "cc_audio"
local AUDIO_CH = 4242
local CTRL_CH = 4243
local speakers = { peripheral.find("speaker") }
local wirelessModem = peripheral.find("modem", function(_, m) return m.isWireless() end)
peripheral.find("modem", rednet.open)
if wirelessModem then
    wirelessModem.open(CTRL_CH)
    wirelessModem.transmit(AUDIO_CH, AUDIO_CH, { cmd = "reboot" })
end

local currentItems = {}
local currentPlayingName = nil
local pendingCtrlCmd = nil

local function sendCtrlState()
    if not wirelessModem then
        wirelessModem = peripheral.find("modem", function(_, m) return m.isWireless() end)
        if wirelessModem then wirelessModem.open(CTRL_CH) end
    end
    if not wirelessModem then return end
    local list = {}
    for i, it in ipairs(currentItems) do
        list[i] = {
            name = it.name,
            badge = it.badge,
            type = it.type,
            file = it.file,
        }
    end
    wirelessModem.transmit(CTRL_CH, CTRL_CH, {
        cmd = "state",
        items = list,
        playing = currentPlayingName,
        vol = AUDIO_VOLUME,
        led = LED_MODE,
    })
end

local function cycleLedMode()
    if LED_MODE == "AMBILIGHT" then
        LED_MODE = "RAINBOW"
    elseif LED_MODE == "RAINBOW" then
        LED_MODE = "OFF"
    else
        LED_MODE = "AMBILIGHT"
    end
end
if rednet.isOpen() then
    rednet.broadcast({ cmd = "reboot" }, AUDIO_PROTOCOL)
end
local dfpwm = require("cc.audio.dfpwm")

local HEX_CHARS = "0123456789abcdef"
local HEX_TO_IDX = {}
for i = 0, 15 do
    HEX_TO_IDX[HEX_CHARS:sub(i + 1, i + 1)] = i
end

local prevAmbi = { left = {}, top = {}, right = {} }

local function glowCell(t, dist, x, y)
    local s0 = math.max(0, math.min(4, math.floor(t)))
    local sFrac = t - s0
    local s = (sFrac > (((x * 3 + y * 5) % 4) / 4)) and math.min(4, s0 + 1) or s0

    local bPos = math.max(0, math.min(2, dist * 2.0))
    local b0 = math.min(2, math.floor(bPos))
    local b1 = math.min(2, b0 + 1)
    local bf = bPos - b0

    local idx0 = s * 3 + b0
    local idx1 = s * 3 + b1
    local c0 = HEX_CHARS:sub(idx0 + 1, idx0 + 1)
    local c1 = HEX_CHARS:sub(idx1 + 1, idx1 + 1)
    local alt = ((x + y) % 2) == 0

    if b0 == b1 or bf < 0.20 then
        return " ", c0, c0
    elseif bf < 0.45 then
        return string.char(alt and 129 or 132), c1, c0
    elseif bf < 0.70 then
        return string.char(alt and 149 or 138), c1, c0
    elseif bf < 0.90 then
        return string.char(alt and 129 or 132), c0, c1
    else
        return " ", c1, c1
    end
end

local function initStrips()
    for side, sm in pairs(strips) do
        sm.setTextScale(0.5)
        sm.setBackgroundColor(colors.black)
        sm.clear()
        sm.setPaletteColor(2 ^ 15, 0, 0, 0)
        local sw, sh = sm.getSize()
        for y = 1, sh do
            local lineCh, lineFg, lineBg = {}, {}, {}
            for x = 1, sw do
                local t, dist
                if side == "left" then
                    t = (sh - y) * 4 / math.max(1, sh - 1)
                    dist = (sw - x) / math.max(1, sw - 1)
                elseif side == "right" then
                    t = (y - 1) * 4 / math.max(1, sh - 1)
                    dist = (x - 1) / math.max(1, sw - 1)
                else
                    t = (x - 1) * 4 / math.max(1, sw - 1)
                    dist = (sh - y) / math.max(1, sh - 1)
                end
                local ch, fg, bg = glowCell(t, dist, x, y)
                lineCh[x], lineFg[x], lineBg[x] = ch, fg, bg
            end
            sm.setCursorPos(1, y)
            sm.blit(table.concat(lineCh), table.concat(lineFg), table.concat(lineBg))
        end
    end
end

local function hsvToRgb(h)
    h = h % 1
    local i = math.floor(h * 6)
    local f = h * 6 - i
    local q = 1 - f
    i = i % 6
    if i == 0 then return 1, f, 0
    elseif i == 1 then return q, 1, 0
    elseif i == 2 then return 0, 1, f
    elseif i == 3 then return 0, q, 1
    elseif i == 4 then return f, 0, 1
    else return 1, 0, q end
end

local function setZoneColor(sm, s, r, g, b, useGradient)
    local base = s * 3
    sm.setPaletteColor(2 ^ base, r, g, b)
    if useGradient then
        sm.setPaletteColor(2 ^ (base + 1), r * 0.55, g * 0.55, b * 0.55)
        sm.setPaletteColor(2 ^ (base + 2), r * 0.18, g * 0.18, b * 0.18)
    else
        sm.setPaletteColor(2 ^ (base + 1), r, g, b)
        sm.setPaletteColor(2 ^ (base + 2), r, g, b)
    end
end

local function updateRainbow(phase)
    local order = { left = 0, top = 5, right = 10 }
    for side, offset in pairs(order) do
        local sm = strips[side]
        if sm then
            for s = 0, 4 do
                local r, g, b = hsvToRgb(phase + (offset + s) / 15)
                setZoneColor(sm, s, r, g, b, false)
            end
            sm.setPaletteColor(2 ^ 15, 0, 0, 0)
        end
    end
end

local function setStripsOff()
    for _, sm in pairs(strips) do
        for i = 0, 15 do
            sm.setPaletteColor(2 ^ i, 0, 0, 0)
        end
    end
end

local function applyAmbilight(palRgb, getBgIdx, w, h, smooth)
    local function sample3x3(cx, cy)
        local sr, sg, sb, cnt = 0, 0, 0, 0
        for dy = -1, 1 do
            local y = math.max(1, math.min(h, cy + dy))
            for dx = -1, 1 do
                local x = math.max(1, math.min(w, cx + dx))
                local rgb = palRgb[getBgIdx(x, y)]
                if rgb then
                    sr = sr + rgb[1]
                    sg = sg + rgb[2]
                    sb = sb + rgb[3]
                    cnt = cnt + 1
                end
            end
        end
        if cnt == 0 then return 0, 0, 0 end
        return sr / cnt, sg / cnt, sb / cnt
    end

    local function setStrip(side, getXY)
        local sm = strips[side]
        if not sm then return end
        local raw = {}
        for s = 0, 4 do
            local x, y = getXY(s)
            local r, g, b = sample3x3(x, y)
            raw[s] = { r, g, b }
        end

        local prev = prevAmbi[side]
        for s = 0, 4 do
            local leftC = raw[math.max(0, s - 1)]
            local midC = raw[s]
            local rightC = raw[math.min(4, s + 1)]
            local tr = leftC[1] * 0.25 + midC[1] * 0.50 + rightC[1] * 0.25
            local tg = leftC[2] * 0.25 + midC[2] * 0.50 + rightC[2] * 0.25
            local tb = leftC[3] * 0.25 + midC[3] * 0.50 + rightC[3] * 0.25
            if smooth and prev[s] then
                tr = prev[s][1] * 0.75 + tr * 0.25
                tg = prev[s][2] * 0.75 + tg * 0.25
                tb = prev[s][3] * 0.75 + tb * 0.25
            end
            prev[s] = { tr, tg, tb }
            setZoneColor(sm, s, tr, tg, tb, true)
        end
        sm.setPaletteColor(2 ^ 15, 0, 0, 0)
    end

    setStrip("left", function(s)
        return 3, math.floor(h - s * (h - 1) / 4 + 0.5)
    end)
    setStrip("top", function(s)
        return math.floor(1 + s * (w - 1) / 4 + 0.5), 3
    end)
    setStrip("right", function(s)
        return w - 2, math.floor(1 + s * (h - 1) / 4 + 0.5)
    end)
end

local function ledBackgroundLoop(hasAmbilight, onEnterAmbilight)
    local phase = 0
    local lastMode = nil
    while true do
        if LED_MODE == "OFF" then
            if lastMode ~= "OFF" then
                setStripsOff()
                lastMode = "OFF"
            end
            sleep(0.1)
        elseif LED_MODE == "RAINBOW" or not hasAmbilight then
            lastMode = LED_MODE
            updateRainbow(phase)
            phase = (phase + 0.008) % 1
            sleep(0.05)
        else
            if lastMode ~= "AMBILIGHT" and onEnterAmbilight then
                onEnterAmbilight()
            end
            lastMode = "AMBILIGHT"
            sleep(0.1)
        end
    end
end

initStrips()

local CHAR_MAP = {}
for m = 0, 31 do
    CHAR_MAP[string.char(35 + m)] = string.char(128 + m)
end

local function yieldNow()
    os.queueEvent("v_yield")
    os.pullEvent("v_yield")
end

local SCALES = { 5, 4.5, 4, 3.5, 3, 2.5, 2, 1.5, 1, 0.5 }
local function fitScale(targetW, targetH)
    for _, s in ipairs(SCALES) do
        mon.setTextScale(s)
        local mw, mh = mon.getSize()
        if mw >= targetW and mh >= targetH then
            return mw, mh
        end
    end
    mon.setTextScale(0.5)
    return mon.getSize()
end

local function resetPalette()
    for i = 0, 15 do
        local c = 2 ^ i
        local r, g, b = term.nativePaletteColor(c)
        mon.setPaletteColor(c, r, g, b)
    end
end

local function formatName(base)
    local s = base:gsub("[_-]+", " ")
    return s:sub(1, 1):upper() .. s:sub(2)
end

local function scanMedia()
    local files = fs.list("")
    local exists = {}
    for _, name in ipairs(files) do
        exists[name] = true
    end

    local items = {}
    local pairedAudio = {}

    for _, name in ipairs(files) do
        if not fs.isDir(name) then
            local base = name:match("^(.+)%.bin$")
            if base then
                local audioFile = base .. ".dfpwm"
                if exists[audioFile] then
                    pairedAudio[audioFile] = true
                    table.insert(items, {
                        name = formatName(base),
                        type = "video",
                        file = name,
                        audio = audioFile,
                        badge = "[VIDEO+AUDIO]",
                        badgeColor = colors.lime
                    })
                else
                    table.insert(items, {
                        name = formatName(base),
                        type = "video",
                        file = name,
                        badge = "[VIDEO]",
                        badgeColor = colors.cyan
                    })
                end
            end
        end
    end

    for _, name in ipairs(files) do
        if not fs.isDir(name) then
            local base = name:match("^(.+)%.dat$")
            if base then
                local f = fs.open(name, "r")
                if f then
                    local hdr = f.readLine() or ""
                    f.close()
                    if hdr:match("^%d+%s+%d+%s+%d+%s+[%d%.]+$") then
                        table.insert(items, {
                            name = formatName(base),
                            type = "gif",
                            file = name,
                            badge = "[GIF]",
                            badgeColor = colors.magenta
                        })
                    elseif hdr:match("^%d+%s+%d+$") then
                        table.insert(items, {
                            name = formatName(base),
                            type = "image",
                            file = name,
                            badge = "[IMAGE]",
                            badgeColor = colors.yellow
                        })
                    end
                end
            end
        end
    end

    for _, name in ipairs(files) do
        if not fs.isDir(name) and not pairedAudio[name] then
            local base = name:match("^(.+)%.dfpwm$")
            if base then
                table.insert(items, {
                    name = formatName(base),
                    type = "audio",
                    file = name,
                    badge = "[AUDIO]",
                    badgeColor = colors.orange
                })
            end
        end
    end

    local typeOrder = { video = 1, audio = 2, gif = 3, image = 4 }
    table.sort(items, function(a, b)
        local oa = typeOrder[a.type] or 9
        local ob = typeOrder[b.type] or 9
        if oa ~= ob then
            return oa < ob
        end
        return a.name:lower() < b.name:lower()
    end)
    return items
end

local function flushInput()
    sleep(0.05)
    os.queueEvent("input_flush")
    while true do
        local ev = os.pullEvent()
        if ev == "input_flush" then break end
    end
end

local function sendVolumeUpdate()
    if wirelessModem then
        wirelessModem.transmit(AUDIO_CH, AUDIO_CH, { cmd = "vol", vol = AUDIO_VOLUME })
    end
end

local function waitForStop()
    sleep(0.25)
    while true do
        local ev, p1, p2, _, msg = os.pullEvent()
        if ev == "monitor_touch" and p1 == mainMonName then return end
        if ev == "key" and (p1 == keys.enter or p1 == keys.q or p1 == keys.space) then
            flushInput()
            return
        end
        if ev == "modem_message" and p2 == CTRL_CH and type(msg) == "table" then
            if msg.cmd == "get_state" then
                sendCtrlState()
            elseif msg.cmd == "vol_up" then
                AUDIO_VOLUME = math.min(3.0, math.floor((AUDIO_VOLUME + 0.5) * 10 + 0.5) / 10)
                sendVolumeUpdate()
                sendCtrlState()
            elseif msg.cmd == "vol_down" then
                AUDIO_VOLUME = math.max(0.0, math.floor((AUDIO_VOLUME - 0.5) * 10 + 0.5) / 10)
                sendVolumeUpdate()
                sendCtrlState()
            elseif msg.cmd == "led_toggle" then
                cycleLedMode()
                if LED_MODE == "OFF" then setStripsOff() end
                sendCtrlState()
            elseif msg.cmd == "stop" then
                return
            elseif msg.cmd == "play" then
                pendingCtrlCmd = msg
                return
            end
        end
    end
end

local function stopAllAudio()
    for _, sp in ipairs(speakers) do
        sp.stop()
    end
    if wirelessModem then
        wirelessModem.transmit(AUDIO_CH, AUDIO_CH, { cmd = "stop" })
    end
end

local function playAudioFile(audioFile, onStart)
    if not wirelessModem then
        wirelessModem = peripheral.find("modem", function(_, m) return m.isWireless() end)
        if wirelessModem then wirelessModem.open(CTRL_CH) end
    end
    if (#speakers == 0 and not wirelessModem) or not audioFile or not fs.exists(audioFile) then return end
    stopAllAudio()

    if wirelessModem then
        sleep(0.05)
        local chunkIdx = 0
        local audioT0 = 0
        local sentBytes = 0
        for chunk in io.lines(audioFile, 4 * 1024) do
            chunkIdx = chunkIdx + 1
            if chunkIdx == 1 then
                wirelessModem.transmit(AUDIO_CH, AUDIO_CH, { cmd = "prep", data = chunk, vol = AUDIO_VOLUME })
                sleep(0.25)
                wirelessModem.transmit(AUDIO_CH, AUDIO_CH, { cmd = "go" })
                audioT0 = os.epoch("utc")
                if onStart then onStart(audioT0) end
                sentBytes = #chunk
            elseif chunkIdx == 2 then
                sleep(0.1)
                wirelessModem.transmit(AUDIO_CH, AUDIO_CH, { cmd = "chunk", data = chunk, vol = AUDIO_VOLUME })
                sentBytes = sentBytes + #chunk
            else
                local waitUntil = audioT0 + ((sentBytes - #chunk) / 6000) * 1000 - 200
                while os.epoch("utc") < waitUntil do
                    sleep(0.05)
                end
                wirelessModem.transmit(AUDIO_CH, AUDIO_CH, { cmd = "chunk", data = chunk, vol = AUDIO_VOLUME })
                sentBytes = sentBytes + #chunk
            end
        end
        local endAt = audioT0 + (sentBytes / 6000) * 1000
        while os.epoch("utc") < endAt do
            sleep(0.05)
        end
        return
    end

    local decoder = dfpwm.make_decoder()
    local firstChunk = true
    for chunk in io.lines(audioFile, 4 * 1024) do
        local buffer = decoder(chunk)
        if firstChunk then
            firstChunk = false
            if onStart then onStart(os.epoch("utc")) end
        end
        local pending = {}
        for i, sp in ipairs(speakers) do pending[i] = sp end
        while #pending > 0 do
            local nextPending = {}
            for _, sp in ipairs(pending) do
                if not sp.playAudio(buffer, AUDIO_VOLUME) then
                    table.insert(nextPending, sp)
                end
            end
            pending = nextPending
            if #pending > 0 then
                os.pullEvent("speaker_audio_empty")
            end
        end
    end
end

local function playVideoItem(item)
    local f = fs.open(item.file, "rb")
    if not f then return end
    local b0 = f.read(1)
    if not b0 or #b0 < 1 then
        f.close()
        return
    end
    local w, h, rawFps, n1, n2, n3, baseHeaderBytes
    if b0:byte(1) == 0 then
        local hdr = f.read(8)
        if not hdr or #hdr < 8 then
            f.close()
            return
        end
        local wh, wl, hh, hl
        wh, wl, hh, hl, rawFps, n1, n2, n3 = hdr:byte(1, 8)
        w = wh * 256 + wl
        h = hh * 256 + hl
        baseHeaderBytes = 9
    else
        local hdr = f.read(5)
        if not hdr or #hdr < 5 then
            f.close()
            return
        end
        w = b0:byte(1)
        h, rawFps, n1, n2, n3 = hdr:byte(1, 5)
        baseHeaderBytes = 6
    end

    local perFramePal = rawFps >= 128
    local fps = perFramePal and (rawFps - 128) or rawFps
    local numFrames = n1 * 65536 + n2 * 256 + n3

    local pal = nil
    if not perFramePal then
        pal = f.read(48)
        f.close()
        if not pal or #pal < 48 then return end
    else
        f.close()
    end

    local mw, mh = fitScale(w, h)
    mon.setBackgroundColor(colors.black)
    mon.clear()
    local palRgb = {}
    if not perFramePal then
        for i = 0, 15 do
            local r, g, b = pal:byte(i * 3 + 1, i * 3 + 3)
            palRgb[i] = { r / 255, g / 255, b / 255 }
            mon.setPaletteColor(2 ^ i, palRgb[i][1], palRgb[i][2], palRgb[i][3])
        end
    else
        for i = 0, 15 do
            palRgb[i] = { 0, 0, 0 }
        end
    end
    if LED_MODE == "OFF" then setStripsOff() end

    local ox = math.max(1, math.floor((mw - w) / 2) + 1)
    local oy = math.max(1, math.floor((mh - h) / 2) + 1)
    local rowBytes = w * 3
    local headerBytes = perFramePal and baseHeaderBytes or (baseHeaderBytes + 48)
    local palOffset = perFramePal and 48 or 0
    local frameBytes = palOffset + h * rowBytes
    local frameMs = 1000 / fps

    local audioStartMs = nil

    local function playVid()
        local vf = fs.open(item.file, "rb")
        if not vf then return end
        vf.read(headerBytes)
        if item.audio and (#speakers > 0 or wirelessModem) then
            for _ = 1, 10 do
                if audioStartMs then break end
                sleep(0.05)
            end
        end
        local startMs = audioStartMs or os.epoch("utc")
        local skipped = 0

        for idx = 0, numFrames - 1 do
            local target = startMs + idx * frameMs
            local now = os.epoch("utc")

            if (now - target) > 80 and skipped < 5 then
                vf.read(frameBytes)
                skipped = skipped + 1
                yieldNow()
            else
                skipped = 0
                local waitMs = target - now
                if waitMs >= 45 then
                    sleep(0.05)
                else
                    yieldNow()
                end
                local body = vf.read(frameBytes)
                if not body or #body < frameBytes then break end
                if perFramePal then
                    for i = 0, 15 do
                        local r, g, b = body:byte(i * 3 + 1, i * 3 + 3)
                        local pr, pg, pb = r / 255, g / 255, b / 255
                        palRgb[i][1], palRgb[i][2], palRgb[i][3] = pr, pg, pb
                        mon.setPaletteColor(2 ^ i, pr, pg, pb)
                    end
                end
                for y = 0, h - 1 do
                    local p = palOffset + y * rowBytes + 1
                    mon.setCursorPos(ox, oy + y)
                    mon.blit(
                        body:sub(p, p + w - 1),
                        body:sub(p + w, p + w * 2 - 1),
                        body:sub(p + w * 2, p + rowBytes - 1)
                    )
                end
                if LED_MODE == "AMBILIGHT" and (idx % 2 == 0) then
                    applyAmbilight(palRgb, function(x, y)
                        local pos = palOffset + (y - 1) * rowBytes + w * 2 + x
                        return HEX_TO_IDX[body:sub(pos, pos)] or 0
                    end, w, h, true)
                end
            end
        end
        vf.close()
    end

    local function playLoop()
        while true do
            audioStartMs = nil
            parallel.waitForAll(playVid, function()
                playAudioFile(item.audio, function(ts) audioStartMs = ts end)
            end)
            sleep(0.2)
        end
    end

    parallel.waitForAny(playLoop, function() ledBackgroundLoop(true) end, waitForStop)
    stopAllAudio()
end

local function playAudioItem(item)
    resetPalette()
    local mw, mh = fitScale(40, 16)
    mon.setBackgroundColor(colors.black)
    mon.clear()

    mon.setCursorPos(1, 2)
    mon.setTextColor(colors.orange)
    mon.write(" Playing audio:")
    mon.setCursorPos(1, 4)
    mon.setTextColor(colors.white)
    mon.write(" " .. item.name)

    local btn = "[ STOP ]"
    local bx = math.max(1, math.floor((mw - #btn) / 2) + 1)
    local by = math.max(6, math.floor(mh * 0.7))
    mon.setCursorPos(bx, by)
    mon.setBackgroundColor(colors.red)
    mon.setTextColor(colors.white)
    mon.write(btn)
    mon.setBackgroundColor(colors.black)

    if #speakers == 0 and not wirelessModem then
        mon.setCursorPos(1, 6)
        mon.setTextColor(colors.red)
        mon.write(" Missing Speaker!")
        waitForStop()
        return
    end

    parallel.waitForAny(function()
        playAudioFile(item.file)
    end, function() ledBackgroundLoop(false) end, waitForStop)
    stopAllAudio()
end

local function playGifItem(item)
    local f = fs.open(item.file, "r")
    if not f then return end
    local hdr = f.readLine()
    local w, h, numFrames, delay = hdr:match("^(%d+)%s+(%d+)%s+(%d+)%s+([%d%.]+)$")
    w, h, numFrames, delay = tonumber(w), tonumber(h), tonumber(numFrames), tonumber(delay)

    local mw, mh = fitScale(w, h)
    mon.setBackgroundColor(colors.black)
    mon.clear()
    local palRgb = {}
    for i = 0, 15 do
        local r, g, b = (f.readLine() or "0 0 0"):match("^(%d+)%s+(%d+)%s+(%d+)$")
        palRgb[i] = { tonumber(r) / 255, tonumber(g) / 255, tonumber(b) / 255 }
        mon.setPaletteColor(2 ^ i, palRgb[i][1], palRgb[i][2], palRgb[i][3])
    end
    if LED_MODE == "OFF" then setStripsOff() end

    local frames = {}
    for idx = 1, numFrames do
        local rows = {}
        for y = 1, h do
            local line = f.readLine()
            if not line then break end
            local raw, fg, bg = line:match("^(%S+)%s+(%S+)%s+(%S+)$")
            if raw and fg and bg then
                rows[y] = { raw:gsub(".", CHAR_MAP), fg, bg }
            end
        end
        frames[idx] = rows
    end
    f.close()

    local ox = math.max(1, math.floor((mw - w) / 2) + 1)
    local oy = math.max(1, math.floor((mh - h) / 2) + 1)

    local function playGifLoop()
        while true do
            for idx = 1, #frames do
                local rows = frames[idx]
                for y = 1, #rows do
                    local row = rows[y]
                    mon.setCursorPos(ox, oy + y - 1)
                    mon.blit(row[1], row[2], row[3])
                end
                if LED_MODE == "AMBILIGHT" then
                    applyAmbilight(palRgb, function(x, y)
                        local row = rows[y]
                        return (row and HEX_TO_IDX[row[3]:sub(x, x)]) or 0
                    end, w, h, true)
                end
                sleep(delay)
            end
        end
    end

    parallel.waitForAny(playGifLoop, function() ledBackgroundLoop(true) end, waitForStop)
end

local function playImageItem(item)
    local f = fs.open(item.file, "r")
    if not f then return end
    local hdr = f.readLine()
    local w, h = hdr:match("^(%d+)%s+(%d+)$")
    w, h = tonumber(w), tonumber(h)

    local mw, mh = fitScale(w, h)
    mon.setBackgroundColor(colors.black)
    mon.clear()
    local palRgb = {}
    for i = 0, 15 do
        local r, g, b = (f.readLine() or "0 0 0"):match("^(%d+)%s+(%d+)%s+(%d+)$")
        palRgb[i] = { tonumber(r) / 255, tonumber(g) / 255, tonumber(b) / 255 }
        mon.setPaletteColor(2 ^ i, palRgb[i][1], palRgb[i][2], palRgb[i][3])
    end

    local ox = math.max(1, math.floor((mw - w) / 2) + 1)
    local oy = math.max(1, math.floor((mh - h) / 2) + 1)

    local imgBg = {}
    for y = 1, h do
        local line = f.readLine()
        if not line then break end
        local raw, fg, bg = line:match("^(%S+)%s+(%S+)%s+(%S+)$")
        if raw and fg and bg then
            imgBg[y] = bg
            mon.setCursorPos(ox, oy + y - 1)
            mon.blit(raw:gsub(".", CHAR_MAP), fg, bg)
        end
    end
    f.close()

    local function applyImgAmbilight()
        applyAmbilight(palRgb, function(x, y)
            local row = imgBg[y]
            return (row and HEX_TO_IDX[row:sub(x, x)]) or 0
        end, w, h, false)
    end
    parallel.waitForAny(function() ledBackgroundLoop(true, applyImgAmbilight) end, waitForStop)
end

local function drawMenu(items, page)
    resetPalette()
    local mw, mh = fitScale(40, 16)
    mon.setBackgroundColor(colors.black)
    mon.clear()

    mon.setCursorPos(1, 1)
    mon.setBackgroundColor(colors.blue)
    mon.setTextColor(colors.white)
    mon.write(string.rep(" ", mw))
    mon.setCursorPos(2, 1)
    mon.write("MEDIA PLAYER")

    local refText = " REFRESH "
    local refX = mw - #refText + 1
    mon.setCursorPos(refX, 1)
    mon.setBackgroundColor(colors.cyan)
    mon.setTextColor(colors.black)
    mon.write(refText)

    local volPlus = "[+]"
    local volLabel = string.format(" Vol:%.1f ", AUDIO_VOLUME)
    local volMinus = "[-]"
    local plusX = refX - #volPlus - 1
    local labelX = plusX - #volLabel
    local minusX = labelX - #volMinus

    mon.setCursorPos(minusX, 1)
    mon.setBackgroundColor(colors.lightBlue)
    mon.setTextColor(colors.black)
    mon.write(volMinus)

    mon.setCursorPos(labelX, 1)
    mon.setBackgroundColor(colors.blue)
    mon.setTextColor(colors.white)
    mon.write(volLabel)

    mon.setCursorPos(plusX, 1)
    mon.setBackgroundColor(colors.lightBlue)
    mon.setTextColor(colors.black)
    mon.write(volPlus)

    local perPage = math.max(1, math.floor((mh - 4) / 2))
    local totalPages = math.max(1, math.ceil(#items / perPage))
    page = math.max(1, math.min(page, totalPages))

    local zones = {}
    table.insert(zones, { x1 = refX, x2 = mw, y = 1, action = "refresh" })
    table.insert(zones, { x1 = minusX, x2 = minusX + #volMinus - 1, y = 1, action = "vol_down" })
    table.insert(zones, { x1 = plusX, x2 = plusX + #volPlus - 1, y = 1, action = "vol_up" })

    if #items == 0 then
        mon.setBackgroundColor(colors.black)
        mon.setTextColor(colors.lightGray)
        mon.setCursorPos(2, 3)
        mon.write("No files found (.bin / .dfpwm / .dat)")
    else
        local startIdx = (page - 1) * perPage + 1
        local endIdx = math.min(#items, startIdx + perPage - 1)
        for i = startIdx, endIdx do
            local rowY = 3 + (i - startIdx) * 2
            local item = items[i]

            mon.setCursorPos(2, rowY)
            mon.setBackgroundColor(colors.gray)
            mon.write(string.rep(" ", math.max(1, mw - 2)))

            local maxName = math.max(1, mw - #item.badge - 5)
            local label = item.name
            if #label > maxName then label = label:sub(1, maxName) end

            mon.setCursorPos(3, rowY)
            mon.setTextColor(colors.white)
            mon.write(label)

            mon.setCursorPos(mw - #item.badge - 1, rowY)
            mon.setTextColor(item.badgeColor)
            mon.write(item.badge)

            table.insert(zones, { x1 = 2, x2 = mw - 1, y = rowY, action = "play", item = item })
        end
    end

    mon.setBackgroundColor(colors.black)
    mon.setCursorPos(2, mh)
    mon.setTextColor(colors.lightGray)
    local ledTag = LED_MODE == "AMBILIGHT" and "AMBI" or LED_MODE
    local ledBtn = "[LED:" .. ledTag .. "]"
    local ledX = mw - #ledBtn - 1
    if totalPages > 1 then
        mon.write("Page " .. page .. "/" .. totalPages)
        ledX = mw - #ledBtn - 14
        if page > 1 then
            local prevBtn = "[ < ]"
            mon.setCursorPos(mw - 12, mh)
            mon.setBackgroundColor(colors.gray)
            mon.setTextColor(colors.white)
            mon.write(prevBtn)
            table.insert(zones, { x1 = mw - 12, x2 = mw - 8, y = mh, action = "prev" })
        end
        if page < totalPages then
            local nextBtn = "[ > ]"
            mon.setCursorPos(mw - 6, mh)
            mon.setBackgroundColor(colors.gray)
            mon.setTextColor(colors.white)
            mon.write(nextBtn)
            table.insert(zones, { x1 = mw - 6, x2 = mw - 2, y = mh, action = "next" })
        end
    else
        mon.write("Click to play")
    end

    mon.setCursorPos(ledX, mh)
    mon.setBackgroundColor(LED_MODE == "OFF" and colors.gray or colors.purple)
    mon.setTextColor(colors.white)
    mon.write(ledBtn)
    table.insert(zones, { x1 = ledX, x2 = ledX + #ledBtn - 1, y = mh, action = "led_toggle" })

    mon.setBackgroundColor(colors.black)
    return zones, page
end

local function truncTerm(s, maxLen)
    if #s <= maxLen then return s end
    if maxLen <= 1 then return s:sub(1, maxLen) end
    return s:sub(1, maxLen - 1) .. "~"
end

local function printTerminalMenu(items, scrollPos, inputBuf)
    local tw, th = term.getSize()
    local listStart = 2
    local listEnd = math.max(listStart, th - 4)
    local listH = listEnd - listStart + 1
    local maxScroll = math.max(1, #items - listH + 1)
    scrollPos = math.max(1, math.min(scrollPos or 1, maxScroll))
    inputBuf = inputBuf or ""

    term.setCursorBlink(false)
    term.setBackgroundColor(colors.black)
    term.setCursorPos(1, 1)
    term.clearLine()
    term.setTextColor(colors.cyan)
    term.write("=== MEDIA PLAYER ===")
    if #items > listH then
        local endShown = math.min(#items, scrollPos + listH - 1)
        local info = string.format("%d-%d/%d", scrollPos, endShown, #items)
        if tw > 24 + #info then
            term.setCursorPos(tw - #info + 1, 1)
            term.setTextColor(colors.lightGray)
            term.write(info)
        end
    end

    if #items == 0 then
        for y = listStart, listEnd do
            term.setCursorPos(1, y)
            term.clearLine()
        end
        term.setCursorPos(1, listStart)
        term.setTextColor(colors.white)
        term.write(truncTerm("No files found.", tw))
    else
        for r = 0, listH - 1 do
            local y = listStart + r
            local idx = scrollPos + r
            term.setCursorPos(1, y)
            term.clearLine()
            if idx <= #items then
                local it = items[idx]
                term.setTextColor(colors.white)
                term.write(truncTerm(string.format("%d. %s %s", idx, it.name, it.badge), tw))
            end
        end
    end

    term.setCursorPos(1, th - 3)
    term.clearLine()
    if #items > listH then
        term.setTextColor(colors.gray)
        term.write(truncTerm("Scroll/arrows: browse | Click: play", tw))
    end

    term.setCursorPos(1, th - 2)
    term.clearLine()
    term.setTextColor(colors.yellow)
    term.write(truncTerm(string.format("Volume: %.1f / 3.0 | LED: %s", AUDIO_VOLUME, LED_MODE), tw))

    term.setCursorPos(1, th - 1)
    term.clearLine()
    term.setTextColor(colors.lightGray)
    term.write(truncTerm("Type name, #, 'vol 1.5', 'led', 'refresh':", tw))

    term.setCursorPos(1, th)
    term.clearLine()
    term.setTextColor(colors.white)
    local maxInput = math.max(1, tw - 2)
    local shownInput = #inputBuf > maxInput and inputBuf:sub(#inputBuf - maxInput + 1) or inputBuf
    term.write("> " .. shownInput)
    term.setCursorPos(3 + #shownInput, th)
    term.setCursorBlink(true)
    return scrollPos, listH
end

local function findItemByInput(items, cmd)
    local n = tonumber(cmd)
    if n and items[n] then return items[n] end
    for _, it in ipairs(items) do
        local stem = it.file:gsub("%.[^%.]+$", ""):lower()
        if it.name:lower() == cmd or stem == cmd then
            return it
        end
    end
    local match = nil
    for _, it in ipairs(items) do
        local stem = it.file:gsub("%.[^%.]+$", ""):lower()
        if it.name:lower():sub(1, #cmd) == cmd or stem:sub(1, #cmd) == cmd then
            if match then return nil end
            match = it
        end
    end
    return match
end

local items = scanMedia()
local page = 1
local termScroll = 1

local function resolveCtrlItem(items, msg)
    if type(msg.file) == "string" then
        for _, it in ipairs(items) do
            if it.file == msg.file then return it end
        end
    end
    local idx = tonumber(msg.index)
    if idx and items[idx] then return items[idx] end
    return nil
end

while true do
    local zones
    local inputBuf = ""
    local listH = 14
    currentItems = items
    currentPlayingName = nil
    sendCtrlState()
    zones, page = drawMenu(items, page)
    termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)

    local chosenAction = nil

    if pendingCtrlCmd then
        local cmdMsg = pendingCtrlCmd
        pendingCtrlCmd = nil
        if cmdMsg.cmd == "play" then
            local it = resolveCtrlItem(items, cmdMsg)
            if not it then
                items = scanMedia()
                currentItems = items
                it = resolveCtrlItem(items, cmdMsg)
            end
            if it then
                chosenAction = { action = "play", item = it }
            end
        end
    end

    if LED_MODE == "OFF" then setStripsOff() end

    if not chosenAction then
        parallel.waitForAny(
            function()
                ledBackgroundLoop(false)
            end,
            function()
                while true do
                    local _, _, ch, _, msg = os.pullEvent("modem_message")
                    if ch == CTRL_CH and type(msg) == "table" then
                        if msg.cmd == "get_state" then
                            sendCtrlState()
                        elseif msg.cmd == "refresh" then
                            term.setCursorBlink(false)
                            chosenAction = { action = "refresh" }
                            return
                        elseif msg.cmd == "vol_up" then
                            term.setCursorBlink(false)
                            chosenAction = { action = "vol_up" }
                            return
                        elseif msg.cmd == "vol_down" then
                            term.setCursorBlink(false)
                            chosenAction = { action = "vol_down" }
                            return
                        elseif msg.cmd == "led_toggle" then
                            term.setCursorBlink(false)
                            chosenAction = { action = "led_toggle" }
                            return
                        elseif msg.cmd == "play" then
                            local it = resolveCtrlItem(items, msg)
                            if not it then
                                items = scanMedia()
                                currentItems = items
                                it = resolveCtrlItem(items, msg)
                            end
                            if it then
                                term.setCursorBlink(false)
                                chosenAction = { action = "play", item = it }
                                return
                            end
                        end
                    end
                end
            end,
            function()
            while true do
                local _, p1, tx, ty = os.pullEvent("monitor_touch")
                if p1 == mainMonName then
                    for _, z in ipairs(zones) do
                        if ty == z.y and tx >= z.x1 and tx <= z.x2 then
                            chosenAction = z
                            return
                        end
                    end
                end
            end
        end,
        function()
            while true do
                local ev, p1, p2, p3 = os.pullEvent()
                if ev == "mouse_scroll" then
                    termScroll = termScroll + p1
                    termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                elseif ev == "term_resize" then
                    termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                elseif ev == "mouse_click" then
                    local _, th = term.getSize()
                    local listStart = 2
                    local listEnd = math.max(listStart, th - 4)
                    if p3 >= listStart and p3 <= listEnd then
                        local idx = termScroll + (p3 - listStart)
                        if items[idx] then
                            term.setCursorBlink(false)
                            chosenAction = { action = "play", item = items[idx] }
                            return
                        end
                    end
                elseif ev == "char" then
                    inputBuf = inputBuf .. p1
                    termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                elseif ev == "key" then
                    if p1 == keys.up then
                        termScroll = termScroll - 1
                        termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                    elseif p1 == keys.down then
                        termScroll = termScroll + 1
                        termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                    elseif p1 == keys.pageUp then
                        termScroll = termScroll - listH
                        termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                    elseif p1 == keys.pageDown then
                        termScroll = termScroll + listH
                        termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                    elseif p1 == keys.backspace then
                        if #inputBuf > 0 then
                            inputBuf = inputBuf:sub(1, #inputBuf - 1)
                            termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                        end
                    elseif p1 == keys.enter then
                        term.setCursorBlink(false)
                        local cmd = inputBuf:match("^%s*(.-)%s*$"):lower()
                        if cmd == "" then return end
                        if cmd == "refresh" then
                            chosenAction = { action = "refresh" }
                            return
                        elseif cmd == "led" then
                            chosenAction = { action = "led_toggle" }
                            return
                        elseif cmd == "led ambi" or cmd == "led ambilight" then
                            LED_MODE = "AMBILIGHT"
                            return
                        elseif cmd == "led rainbow" then
                            LED_MODE = "RAINBOW"
                            return
                        elseif cmd == "led off" then
                            LED_MODE = "OFF"
                            return
                        elseif cmd == "+" then
                            chosenAction = { action = "vol_up" }
                            return
                        elseif cmd == "-" then
                            chosenAction = { action = "vol_down" }
                            return
                        end
                        local volNum = cmd:match("^vol%s+([%d%.]+)$") or cmd:match("^volume%s+([%d%.]+)$")
                        if volNum then
                            local v = tonumber(volNum)
                            if v then
                                AUDIO_VOLUME = math.max(0.0, math.min(3.0, math.floor(v * 10 + 0.5) / 10))
                                sendVolumeUpdate()
                            end
                            return
                        end
                        local it = findItemByInput(items, cmd)
                        if it then
                            chosenAction = { action = "play", item = it }
                            return
                        else
                            local tw, th = term.getSize()
                            term.setCursorPos(1, th - 3)
                            term.clearLine()
                            term.setTextColor(colors.red)
                            term.write(truncTerm("Not found: " .. cmd, tw))
                            term.setTextColor(colors.white)
                            sleep(1)
                            inputBuf = ""
                            termScroll, listH = printTerminalMenu(items, termScroll, inputBuf)
                        end
                    end
                end
            end
        end
        )
    end

    if chosenAction then
        term.setCursorBlink(false)
        if chosenAction.action == "refresh" then
            items = scanMedia()
            page = 1
            termScroll = 1
        elseif chosenAction.action == "vol_down" then
            AUDIO_VOLUME = math.max(0.0, math.floor((AUDIO_VOLUME - 0.5) * 10 + 0.5) / 10)
            sendVolumeUpdate()
        elseif chosenAction.action == "vol_up" then
            AUDIO_VOLUME = math.min(3.0, math.floor((AUDIO_VOLUME + 0.5) * 10 + 0.5) / 10)
            sendVolumeUpdate()
        elseif chosenAction.action == "led_toggle" then
            if LED_MODE == "AMBILIGHT" then
                LED_MODE = "RAINBOW"
            elseif LED_MODE == "RAINBOW" then
                LED_MODE = "OFF"
            else
                LED_MODE = "AMBILIGHT"
            end
        elseif chosenAction.action == "prev" then
            page = page - 1
        elseif chosenAction.action == "next" then
            page = page + 1
        elseif chosenAction.action == "play" then
            local it = chosenAction.item
            currentPlayingName = it.name
            sendCtrlState()
            term.clear()
            term.setCursorPos(1, 1)
            print("Playing: " .. it.name)
            print("(Click monitor or press Enter/Space/Q to STOP)")
            if it.type == "video" then
                playVideoItem(it)
            elseif it.type == "audio" then
                playAudioItem(it)
            elseif it.type == "gif" then
                playGifItem(it)
            elseif it.type == "image" then
                playImageItem(it)
            end
            currentPlayingName = nil
            items = scanMedia()
        end
    end
end
