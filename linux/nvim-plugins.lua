-- Run one linux/nvim-plugins.sh step inside headless Neovim, after the user's
-- config has loaded. Headless `nvim +cmd +qa` exits 0 even when the command
-- fails, so every step verifies its result and exits with `cq` on failure.
local step = vim.env.DOTFILES_NVIM_STEP

local function report(msg)
	io.stderr:write("\n" .. msg .. "\n")
end

local function lazy_config()
	-- init.lua clones lazy.nvim on first start; a failed clone leaves it unloaded.
	if not package.loaded.lazy then
		error("lazy.nvim is not loaded; its bootstrap clone may have failed")
	end
	return require("lazy.core.config")
end

local function plugin_opts(name)
	local plugin = lazy_config().plugins[name]
	if not plugin then
		error("plugin is not configured: " .. name)
	end
	return require("lazy.core.plugin").values(plugin, "opts", false)
end

-- go.nvim's build runs require("go.install").update_all_sync(), which reports
-- failed `go install`s only as notifications, so Lazy does not see them.
-- Return the go.nvim tools that are neither on PATH nor in Go's install
-- directory (GOBIN, else the first GOPATH entry's bin, else ~/go/bin).
local function missing_go_tools()
	local function go_env(name)
		local value = vim.fn.system({ "go", "env", name })
		if vim.v.shell_error ~= 0 then
			return ""
		end
		return vim.trim(value)
	end
	local bin = go_env("GOBIN")
	if bin == "" then
		local gopath = vim.split(go_env("GOPATH"), ":", { trimempty = true })[1]
		bin = (gopath or (vim.env.HOME .. "/go")) .. "/bin"
	end
	local missing = {}
	for _, tool in ipairs(require("go.install").tools) do
		if vim.fn.executable(tool) ~= 1 and vim.fn.executable(bin .. "/" .. tool) ~= 1 then
			missing[#missing + 1] = tool
		end
	end
	table.sort(missing)
	return missing
end

local function lazy_step()
	local config = lazy_config()
	require("lazy").sync({ wait = true, show = false })
	local failed = {}
	for name, plugin in pairs(config.plugins) do
		local errored = false
		for _, task in ipairs(plugin._.tasks or {}) do
			if task:has_errors() then
				errored = true
			end
		end
		if errored or not plugin._.installed then
			failed[#failed + 1] = name
		end
	end
	table.sort(failed)
	local problems = {}
	if #failed > 0 then
		problems[#problems + 1] = "Lazy plugins not installed or with errors: " .. table.concat(failed, " ")
	end
	local go = config.plugins["go.nvim"]
	if go and go._.installed then
		if vim.fn.executable("go") ~= 1 then
			problems[#problems + 1] = "go.nvim Go tools need `go` on PATH"
		else
			local missing = missing_go_tools()
			if #missing > 0 then
				-- The build runs only when go.nvim is installed or updated, so
				-- install the missing tools here to let a rerun recover.
				require("go.install").install_all_sync()
				missing = missing_go_tools()
			end
			if #missing > 0 then
				problems[#problems + 1] = "go.nvim Go tools not installed: " .. table.concat(missing, " ")
			end
		end
	end
	if #problems > 0 then
		error(table.concat(problems, "\n"))
	end
end

local function treesitter_step()
	-- Actively install every configured parser that is not loadable. Arborist's
	-- own startup installs skip parsers whose lock is held (for example by a
	-- clone left running when the Lazy step's Neovim quit) and never install
	-- parsers on its ignore list (such as gitcommit), so retry each missing
	-- parser once its lock is free. A failed parser is recorded, not retried.
	local parsers = require("config.treesitter-parsers")
	local install = require("arborist.install")
	local building, failed = {}, {}
	local function missing()
		local m = {}
		for _, lang in ipairs(parsers) do
			if not pcall(vim.treesitter.language.inspect, lang) then
				m[#m + 1] = lang
			end
		end
		return m
	end
	local last_start = -math.huge
	local function start_installs()
		if vim.uv.now() - last_start < 2000 then
			return
		end
		last_start = vim.uv.now()
		local todo = {}
		for _, lang in ipairs(missing()) do
			if not building[lang] and not failed[lang] and not install.is_installing(lang) then
				todo[#todo + 1] = lang
				building[lang] = true
			end
		end
		if #todo == 0 then
			return
		end
		install.install_batch(todo, function(results)
			for _, lang in ipairs(todo) do
				building[lang] = nil
				if results[lang] then
					failed[lang] = results[lang]
				elseif not pcall(vim.treesitter.language.inspect, lang) then
					-- Do not rebuild a parser that built but still does not load.
					failed[lang] = "Arborist reported a successful build, but the parser does not load"
				end
			end
		end)
	end
	-- Safety net: linux/nvim-plugins.sh also wraps this step in `timeout 900`.
	vim.wait(890000, function()
		start_installs()
		for _, lang in ipairs(missing()) do
			if not failed[lang] then
				return false
			end
		end
		return true
	end, 2000)
	local m = missing()
	if #m > 0 then
		local lines = { "Missing Tree-sitter parsers: " .. table.concat(m, " ") }
		for _, lang in ipairs(m) do
			local reason = failed[lang] and tostring(failed[lang]):gsub("\n", " ") or "not installed before the timeout"
			lines[#lines + 1] = "  " .. lang .. ": " .. reason
		end
		error(table.concat(lines, "\n"))
	end
end

local function mason_step()
	lazy_config()
	if vim.fn.exists(":MasonToolsInstallSync") ~= 2 then
		error("MasonToolsInstallSync is not available")
	end
	vim.cmd("MasonToolsInstallSync")

	-- mason-tool-installer entries are Mason package names; mason-lspconfig
	-- entries are lspconfig server names, installed in the background.
	local wanted = {}
	for _, entry in ipairs(plugin_opts("mason-tool-installer.nvim").ensure_installed or {}) do
		wanted[#wanted + 1] = type(entry) == "table" and entry[1] or entry
	end
	local to_package = require("mason-lspconfig").get_mappings().lspconfig_to_package
	for _, server in ipairs(plugin_opts("mason-lspconfig.nvim").ensure_installed or {}) do
		wanted[#wanted + 1] = to_package[server] or server
	end

	-- Mason's installer compiler reports PLATFORM_UNSUPPORTED for a package
	-- with no build for this platform (such as selene on linux-arm64); that is
	-- a warning, not a failure.
	local compiler = require("mason-core.installer.compiler")
	local function unsupported_platform(pkg)
		local ok, result = pcall(compiler.parse, pkg.spec, {})
		return ok and result:is_failure() and result:err_or_nil() == "PLATFORM_UNSUPPORTED"
	end

	local registry = require("mason-registry")
	local packages, failed = {}, {}
	for _, name in ipairs(wanted) do
		local ok, pkg = pcall(registry.get_package, name)
		if ok and not pkg:is_installed() and unsupported_platform(pkg) then
			report("Warning: Mason package " .. name .. " is not supported on this platform; skipping it.")
		elseif ok then
			if not pkg:is_installed() and not pkg:is_installing() then
				pkg:install()
			end
			packages[#packages + 1] = pkg
		else
			failed[#failed + 1] = name .. " (unknown package)"
		end
	end
	vim.wait(600000, function()
		for _, pkg in ipairs(packages) do
			if pkg:is_installing() then
				return false
			end
		end
		return true
	end, 1000)
	for _, pkg in ipairs(packages) do
		if not pkg:is_installed() then
			failed[#failed + 1] = pkg.name
		end
	end
	if #failed > 0 then
		error("Mason packages not installed: " .. table.concat(failed, " "))
	end
end

local steps = { lazy = lazy_step, treesitter = treesitter_step, mason = mason_step }
local ok, err = pcall(function()
	local run = steps[step]
	if not run then
		error("unknown step: " .. tostring(step))
	end
	run()
end)
if ok then
	vim.cmd("qa!")
else
	report(tostring(err))
	vim.cmd("cq!")
end
