local elapsed = 3
local pendingArea

local function beginArea()
    if not grade_assist.area_request or not grade_assist.area_publish then return end
    local request = grade_assist.area_request()
    if not request then return end
    local token, line = string.match(request, "^([a-f0-9]+) ([^\r\n]+)$")
    if not token or #token ~= 32 then return end
    pendingArea = { token = token, point = string.gmatch(line, "%S+"), heights = {} }
end

local function sampleAreaBatch()
    local scan = pendingArea
    -- Spread the footprint across frames to stay within the game's Luau render budget.
    for _ = 1, 48 do
        local xField = scan.point()
        if not xField then
            if #scan.heights > 0 then
                grade_assist.area_publish(scan.token.." "..table.concat(scan.heights,","))
            end
            pendingArea = nil
            return
        end
        local zField = scan.point()
        local x, z = tonumber(xField), tonumber(zField)
        if not x or not z or not (math.abs(x)<=1000000 and math.abs(z)<=1000000)
            or #scan.heights>=1536 then
            pendingArea = nil
            return
        end
        local height = terrain.height(x,z)
        scan.heights[#scan.heights+1] = if type(height)=="number" and math.abs(height)<10000
            then string.format("%.4f",height) else "-"
    end
end

function render(dt)
    if not grade_assist or not terrain or not loader then return end
    elapsed += dt
    if pendingArea then
        sampleAreaBatch()
        return
    end
    if elapsed < 3 then return end
    elapsed %= 3
    beginArea()
    local config = grade_assist.request()
    if not config then return end
    local token, line = string.match(config, "^([a-f0-9]+) ([^\r\n]+)$")
    if not token or #token ~= 32 then return end
    local points = {}
    for value in string.gmatch(line, "%S+") do
        local n = tonumber(value)
        if not n or math.abs(n) > 1000000 then return end
        points[#points+1] = n
    end
    if #points ~= 4 then return end
    local ax, az, bx, bz = points[1], points[2], points[3], points[4]
    local distance = math.sqrt((bx-ax)^2 + (bz-az)^2)
    if distance < 0.000001 then return end
    local intervals = math.clamp(math.ceil(distance / 0.25), 1, 128)
    local heights = {}
    for i = 0, intervals do
        local t = i / intervals
        local height = terrain.height(ax+(bx-ax)*t, az+(bz-az)*t)
        heights[i+1] = if type(height)=="number" and math.abs(height)<10000
            then string.format("%.4f",height) else "-"
    end
    grade_assist.publish(token.." "..table.concat(heights,","))
end
