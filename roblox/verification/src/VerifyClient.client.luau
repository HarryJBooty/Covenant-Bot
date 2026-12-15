-- The verification screen: enter the code, check the Discord account, done.

local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")

local localPlayer = Players.LocalPlayer
local remote = ReplicatedStorage:WaitForChild("Verify") :: RemoteFunction

local COLORS = {
	Panel = Color3.fromRGB(16, 11, 28),
	Field = Color3.fromRGB(30, 21, 52),
	Accent = Color3.fromRGB(122, 60, 255),
	Glow = Color3.fromRGB(53, 201, 255),
	Text = Color3.fromRGB(238, 234, 250),
	Muted = Color3.fromRGB(164, 154, 190),
	Bad = Color3.fromRGB(255, 122, 122),
	Good = Color3.fromRGB(94, 226, 160),
}
local TITLE_FONT = Font.new("rbxasset://fonts/families/Michroma.json")
local BODY_FONT = Font.new("rbxasset://fonts/families/GothamSSm.json", Enum.FontWeight.Medium)
local PANEL_SIZE = Vector2.new(460, 350)

local function Round(target : Instance, radius : number)
	local corner = Instance.new("UICorner")
	corner.CornerRadius = UDim.new(0, radius)
	corner.Parent = target
end

local gui = Instance.new("ScreenGui")
gui.Name = "Verify"
gui.ResetOnSpawn = false
gui.IgnoreGuiInset = true
gui.ZIndexBehavior = Enum.ZIndexBehavior.Sibling

local panel = Instance.new("Frame")
panel.Name = "Panel"
panel.AnchorPoint = Vector2.new(0.5, 0.5)
panel.Position = UDim2.fromScale(0.5, 0.5)
panel.Size = UDim2.fromOffset(PANEL_SIZE.X, PANEL_SIZE.Y)
panel.BackgroundColor3 = COLORS.Panel
panel.BackgroundTransparency = 0.04
panel.BorderSizePixel = 0
panel.Parent = gui
Round(panel, 14)
local stroke = Instance.new("UIStroke")
stroke.Color = COLORS.Accent
stroke.Thickness = 2
stroke.Parent = panel
local scale = Instance.new("UIScale")
scale.Parent = panel

local function NewLabel(name : string, y : number, height : number, size : number, color : Color3, font : Font) : TextLabel
	local label = Instance.new("TextLabel")
	label.Name = name
	label.BackgroundTransparency = 1
	label.FontFace = font
	label.Position = UDim2.fromOffset(28, y)
	label.Size = UDim2.new(1, -56, 0, height)
	label.Text = ""
	label.TextColor3 = color
	label.TextSize = size
	label.TextWrapped = true
	label.Parent = panel
	return label
end

local title = NewLabel("Title", 26, 30, 22, COLORS.Text, TITLE_FONT)
local info = NewLabel("Info", 66, 60, 16, COLORS.Muted, BODY_FONT)
local message = NewLabel("Message", 284, 46, 15, COLORS.Bad, BODY_FONT)

local codeBox = Instance.new("TextBox")
codeBox.Name = "Code"
codeBox.Position = UDim2.fromOffset(28, 138)
codeBox.Size = UDim2.new(1, -56, 0, 66)
codeBox.BackgroundColor3 = COLORS.Field
codeBox.BorderSizePixel = 0
codeBox.ClearTextOnFocus = false
codeBox.FontFace = TITLE_FONT
codeBox.PlaceholderColor3 = Color3.fromRGB(95, 82, 130)
codeBox.PlaceholderText = "000000"
codeBox.Text = ""
codeBox.TextColor3 = COLORS.Glow
codeBox.TextSize = 34
codeBox.Parent = panel
Round(codeBox, 10)

-- Shown in the code box's place when asking whether this is the right account.
local accountLabel = NewLabel("Account", 138, 66, 26, COLORS.Glow, BODY_FONT)
accountLabel.TextTruncate = Enum.TextTruncate.AtEnd
accountLabel.TextWrapped = false

local function NewButton(name : string, color : Color3) : TextButton
	local button = Instance.new("TextButton")
	button.Name = name
	button.BackgroundColor3 = color
	button.BorderSizePixel = 0
	button.FontFace = BODY_FONT
	button.TextColor3 = COLORS.Text
	button.TextSize = 18
	button.Parent = panel
	Round(button, 10)
	return button
end

local mainButton = NewButton("Main", COLORS.Accent)
local backButton = NewButton("Back", COLORS.Field)
backButton.Text = "That's not me"

type Step = "Code" | "Confirm" | "Done"
local step : Step = "Code"
local code = ""
local busy = false

local function ShowMessage(text : string, color : Color3?)
	message.Text = text
	message.TextColor3 = color or COLORS.Bad
end

local function Show(newStep : Step)
	step = newStep
	codeBox.Visible = step == "Code"
	accountLabel.Visible = step ~= "Code"
	backButton.Visible = step == "Confirm"
	mainButton.Visible = step ~= "Done"
	ShowMessage("")

	local half = step == "Confirm"
	mainButton.Position = if half then UDim2.new(0.5, 6, 0, 222) else UDim2.fromOffset(28, 222)
	mainButton.Size = if half then UDim2.new(0.5, -34, 0, 50) else UDim2.new(1, -56, 0, 50)
	backButton.Position = UDim2.fromOffset(28, 222)
	backButton.Size = UDim2.new(0.5, -34, 0, 50)

	if step == "Code" then
		title.Text = "VERIFICATION"
		info.Text = "Use /verify in the Covenant Discord, then enter your 6-digit code here."
		mainButton.Text = "Continue"
	elseif step == "Confirm" then
		title.Text = "IS THIS YOU?"
		info.Text = "Your Roblox account will be linked to this Discord account. Only continue if it's yours."
		mainButton.Text = "Yes, link it"
	end
end

local function Ask(action : string) : any
	busy = true
	mainButton.BackgroundTransparency = 0.5
	ShowMessage("Checking...", COLORS.Muted)
	local ok, result = pcall(function()
		return remote:InvokeServer(action, code)
	end)
	busy = false
	mainButton.BackgroundTransparency = 0
	if ok and typeof(result) == "table" then
		return result
	end
	return { Ok = false, Message = "The server didn't answer. Try again." }
end

local function Continue()
	if busy then
		return
	end
	if step == "Code" then
		code = codeBox.Text
		if #code ~= 6 then
			ShowMessage("A code is 6 digits.")
			return
		end
		local result = Ask("Lookup")
		if not result.Ok then
			ShowMessage(result.Message)
			return
		end
		accountLabel.Text = "@" .. tostring(result.DiscordName)
		Show("Confirm")
	elseif step == "Confirm" then
		local result = Ask("Confirm")
		if not result.Ok then
			ShowMessage(result.Message)
			return
		end
		Show("Done")
		title.Text = "VERIFIED"
		accountLabel.Text = result.Nickname or localPlayer.Name
		info.Text = if result.Nickname
			then "You're linked as " .. tostring(result.Rank) .. ". Your Discord roles are ready."
			else "You're linked. Roblox is slow right now, so your roles will arrive in a few minutes."
		ShowMessage("You can leave the game now.", COLORS.Good)
	end
end

codeBox:GetPropertyChangedSignal("Text"):Connect(function()
	-- Digits only, so a code copied as "123 456" works too.
	local digits = string.sub((string.gsub(codeBox.Text, "%D", "")), 1, 6)
	if digits ~= codeBox.Text then
		codeBox.Text = digits
	end
end)
codeBox.FocusLost:Connect(function(enterPressed : boolean)
	if enterPressed then
		Continue()
	end
end)
mainButton.Activated:Connect(Continue)
backButton.Activated:Connect(function()
	if not busy then
		codeBox.Text = ""
		Show("Code")
	end
end)

local function FitToScreen()
	local available = gui.AbsoluteSize
	scale.Scale = math.clamp(math.min((available.X - 24) / PANEL_SIZE.X, (available.Y - 24) / PANEL_SIZE.Y), 0.4, 1.2)
end
gui:GetPropertyChangedSignal("AbsoluteSize"):Connect(FitToScreen)

Show("Code")
gui.Parent = localPlayer:WaitForChild("PlayerGui")
FitToScreen()
