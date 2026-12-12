-- Wireless Audio Receiver for CC:Tweaked Media Player
-- Place on a separate Computer with a Wireless/Ender Modem and one or more Speakers.
-- Receives synchronized DFPWM audio chunks from the main player on channel 4242.

local AUDIO_CH = 4242
local modem = peripheral.find("modem", function(_, m) return m.isWireless() end) or peripheral.find("modem")
if not modem then
    print("Error: Wireless/Ender Modem not found!")
    return
end
modem.open(AUDIO_CH)

local speakers = { peripheral.find("speaker") }
if #speakers == 0 then
    print("Error: No Speaker attached!")
    return
end

local dfpwm = require("cc.audio.dfpwm")
local dec = dfpwm.make_decoder()
local VOLUME = 3.0
local queue = {}
local count = 0
local gen = 0
local readyEntry = nil

local function stopAll()
    gen = gen + 1
    queue = {}
    readyEntry = nil
    for _, sp in ipairs(speakers) do
        sp.stop()
    end
    dec = dfpwm.make_decoder()
    os.queueEvent("audio_stop")
end

print("Wireless Speaker #" .. os.getComputerID() .. " ready (ch " .. AUDIO_CH .. ", " .. #speakers .. "x speaker)...")

local function recvLoop()
    while true do
        local _, _, ch, _, msg = os.pullEvent("modem_message")
        if ch == AUDIO_CH and type(msg) == "table" then
            if msg.cmd == "stop" then
                stopAll()
                print("STOP")
            elseif msg.cmd == "reboot" then
                stopAll()
                os.reboot()
            elseif msg.cmd == "prep" and type(msg.data) == "string" then
                stopAll()
                count = 1
                readyEntry = { buf = dec(msg.data), vol = tonumber(msg.vol) or VOLUME, gen = gen }
            elseif msg.cmd == "go" then
                if readyEntry and readyEntry.gen == gen then
                    local e = readyEntry
                    readyEntry = nil
                    for _, sp in ipairs(speakers) do
                        sp.playAudio(e.buf, e.vol)
                    end
                end
            elseif msg.cmd == "vol" and tonumber(msg.vol) then
                VOLUME = tonumber(msg.vol)
                if readyEntry then readyEntry.vol = VOLUME end
                for _, e in ipairs(queue) do e.vol = VOLUME end
            elseif msg.cmd == "chunk" and type(msg.data) == "string" then
                count = count + 1
                local buf = dec(msg.data)
                table.insert(queue, { buf = buf, vol = tonumber(msg.vol) or VOLUME, gen = gen })
                if count == 1 or count % 10 == 0 then
                    print("Received chunk #" .. count .. " (" .. #msg.data .. " B)")
                end
                os.queueEvent("audio_queued")
            end
        end
    end
end

local function playLoop()
    while true do
        if #queue > 0 then
            local myGen = gen
            local entry = table.remove(queue, 1)
            if entry.gen == gen then
                local buf = entry.buf
                local pending = {}
                for i, sp in ipairs(speakers) do pending[i] = sp end
                while #pending > 0 and myGen == gen do
                    local nextPending = {}
                    for _, sp in ipairs(pending) do
                        if not sp.playAudio(buf, VOLUME) then
                            table.insert(nextPending, sp)
                        end
                    end
                    pending = nextPending
                    if #pending > 0 and myGen == gen then
                        while true do
                            local ev = os.pullEvent()
                            if ev == "audio_stop" or myGen ~= gen then break end
                            if ev == "speaker_audio_empty" then break end
                        end
                    end
                end
            end
        else
            os.pullEvent("audio_queued")
        end
    end
end

parallel.waitForAll(recvLoop, playLoop)
