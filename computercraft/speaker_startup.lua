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
local qHead, qTail = 1, 0
local count = 0
local gen = 0
local readyEntry = nil

local function stopAll()
    gen = gen + 1
    queue = {}
    qHead, qTail = 1, 0
    readyEntry = nil
    for i = 1, #speakers do
        speakers[i].stop()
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
                VOLUME = tonumber(msg.vol) or VOLUME
                readyEntry = { buf = dec(msg.data), gen = gen }
            elseif msg.cmd == "go" then
                if readyEntry and readyEntry.gen == gen then
                    local e = readyEntry
                    readyEntry = nil
                    for i = 1, #speakers do
                        speakers[i].playAudio(e.buf, VOLUME)
                    end
                end
            elseif msg.cmd == "vol" and tonumber(msg.vol) then
                VOLUME = tonumber(msg.vol)
            elseif msg.cmd == "chunk" and type(msg.data) == "string" then
                count = count + 1
                qTail = qTail + 1
                queue[qTail] = { data = msg.data, gen = gen }
                if count == 1 or count % 10 == 0 then
                    print("Received chunk #" .. count .. " (" .. #msg.data .. " B)")
                end
                os.queueEvent("audio_queued")
            end
        end
    end
end

local function waitSpeakerOrStop(myGen)
    while true do
        local ev = os.pullEvent()
        if ev == "audio_stop" or myGen ~= gen then return false end
        if ev == "speaker_audio_empty" then return true end
    end
end

local function playLoop()
    local singleSpeaker = (#speakers == 1) and speakers[1] or nil
    while true do
        if qHead <= qTail then
            local myGen = gen
            local entry = queue[qHead]
            queue[qHead] = nil
            qHead = qHead + 1
            if qHead > qTail then
                qHead, qTail = 1, 0
            end

            if entry and entry.gen == gen then
                local buf = dec(entry.data)
                if singleSpeaker then
                    while myGen == gen and not singleSpeaker.playAudio(buf, VOLUME) do
                        if not waitSpeakerOrStop(myGen) then break end
                    end
                else
                    local pending = {}
                    for i = 1, #speakers do pending[i] = speakers[i] end
                    while #pending > 0 and myGen == gen do
                        local nextPending = {}
                        for i = 1, #pending do
                            if not pending[i].playAudio(buf, VOLUME) then
                                nextPending[#nextPending + 1] = pending[i]
                            end
                        end
                        pending = nextPending
                        if #pending > 0 and myGen == gen then
                            if not waitSpeakerOrStop(myGen) then break end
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
