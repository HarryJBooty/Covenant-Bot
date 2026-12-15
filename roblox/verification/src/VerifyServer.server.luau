-- Passes codes from the player to the Covenant Discord bot. Which Roblox account is verifying always
-- comes from the player object here, never from the client.

local HttpService = game:GetService("HttpService")
local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")

-- The bot's address, without a slash at the end, e.g. "https://something.up.railway.app".
-- Empty means not connected yet.
local API_URL = "https://superb-achievement-production-b12ac503.up.railway.app"
-- Name of the secret holding the bot's key (Creator Dashboard > this game > Secrets). Never put the key
-- itself in a script.
local SECRET_NAME = "CovenantApiKey"
-- Seconds between two requests by one player.
local COOLDOWN = 1.5

local ROUTES = {
	Lookup = "/v1/verify/lookup", -- whose code is this?
	Confirm = "/v1/verify/confirm", -- yes, link me
}

local remote = Instance.new("RemoteFunction")
remote.Name = "Verify"
remote.Parent = ReplicatedStorage

local lastRequest : { [Player] : number } = {}
local busy : { [Player] : boolean } = {}

local function Fail(message : string)
	return { Ok = false, Message = message }
end

local function Call(path : string, data : any)
	if API_URL == "" then
		return Fail("Verification isn't connected yet. Check back soon.")
	end
	local ok, response = pcall(function()
		return HttpService:RequestAsync({
			Url = API_URL .. path,
			Method = "POST",
			Headers = {
				["Content-Type"] = "application/json",
				["X-Covenant-Key"] = HttpService:GetSecret(SECRET_NAME),
			},
			Body = HttpService:JSONEncode(data),
		})
	end)
	if not ok then
		warn("VerifyServer: request failed: " .. tostring(response))
		return Fail("Couldn't reach Discord. Try again in a moment.")
	end
	local decoded, result = pcall(function()
		return HttpService:JSONDecode(response.Body)
	end)
	if not decoded or typeof(result) ~= "table" then
		warn("VerifyServer: unexpected answer, HTTP " .. response.StatusCode)
		return Fail("The bot isn't answering properly. Try again in a minute.")
	end
	if not response.Success then
		warn("VerifyServer: refused, HTTP " .. response.StatusCode .. ": " .. tostring(result.error))
		return Fail(if typeof(result.error) == "string" then result.error else "The bot refused that.")
	end
	return { Ok = true, DiscordName = result.discordName, Nickname = result.nickname, Message = result.message }
end

remote.OnServerInvoke = function(player : Player, action : any, code : any)
	local route = if typeof(action) == "string" then ROUTES[action] else nil
	if not route or typeof(code) ~= "string" or not string.match(code, "^%d%d%d%d%d%d$") then
		return Fail("A code is 6 digits.")
	end
	local now = os.clock()
	if busy[player] or now - (lastRequest[player] or -math.huge) < COOLDOWN then
		return Fail("One moment, then try again.")
	end
	busy[player] = true
	lastRequest[player] = now
	local result = Call(route, { robloxId = player.UserId, code = code })
	busy[player] = nil
	return result
end

Players.PlayerRemoving:Connect(function(player : Player)
	lastRequest[player] = nil
	busy[player] = nil
end)
