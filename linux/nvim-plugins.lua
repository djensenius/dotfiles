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
	if #failed > 0 then
		error("Lazy plugins not installed or with errors: " .. table.concat(failed, " "))
	end
end

local function treesitter_step()
	-- Wait until every configured parser is loadable; report any that are not.
	local parsers = require("config.treesitter-parsers")
	local function missing()
		local m = {}
		for _, lang in ipairs(parsers) do
			if not pcall(vim.treesitter.language.inspect, lang) then
				m[#m + 1] = lang
			end
		end
		return m
	end
	if not vim.wait(890000, function()
		return #missing() == 0
	end, 2000) then
		error("Missing Tree-sitter parsers: " .. table.concat(missing(), " "))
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

	local registry = require("mason-registry")
	local packages, failed = {}, {}
	for _, name in ipairs(wanted) do
		local ok, pkg = pcall(registry.get_package, name)
		if ok then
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
