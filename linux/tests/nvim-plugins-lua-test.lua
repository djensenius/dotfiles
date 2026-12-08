-- Run linux/nvim-plugins.lua's Mason step against stub Neovim, lazy.nvim and
-- Mason modules. Usage: lua linux/tests/nvim-plugins-lua-test.lua
-- The stubs replace the Neovim and require globals the script uses.
--# selene: allow(global_usage)
local script = arg[0]:gsub("tests/nvim%-plugins%-lua%-test%.lua$", "nvim-plugins.lua")

-- Run the Mason step once. `packages` maps package name to
-- { installed = bool, install_ok = bool, parse_error = string? }.
local function run_mason(packages)
	local calls, stderr, exit = {}, {}, nil
	local stub_modules = {
		["lazy.core.config"] = {
			plugins = {
				["mason-tool-installer.nvim"] = {
					opts = { ensure_installed = { "stylua", { "selene", version = "1" } } },
				},
				["mason-lspconfig.nvim"] = { opts = { ensure_installed = { "lua_ls" } } },
			},
		},
		["lazy.core.plugin"] = {
			values = function(plugin)
				return plugin.opts
			end,
		},
		["mason-lspconfig"] = {
			get_mappings = function()
				return { lspconfig_to_package = { lua_ls = "lua-language-server" } }
			end,
		},
		["mason-core.installer.compiler"] = {
			parse = function(spec, _)
				local err = packages[spec.name] and packages[spec.name].parse_error
				return {
					is_failure = function()
						return err ~= nil
					end,
					err_or_nil = function()
						return err
					end,
				}
			end,
		},
		["mason-registry"] = {
			get_package = function(name)
				local state = packages[name]
				if not state then
					error("Cannot find package " .. name)
				end
				return {
					name = name,
					spec = { name = name },
					is_installed = function()
						return state.installed
					end,
					is_installing = function()
						return false
					end,
					install = function()
						calls[#calls + 1] = "install " .. name
						state.installed = state.install_ok
					end,
				}
			end,
		},
	}
	for name in pairs(stub_modules) do
		package.loaded[name] = nil
	end
	package.loaded.lazy = {}
	local original_require = require
	_G.require = function(name)
		return stub_modules[name] or original_require(name)
	end
	_G.vim = {
		env = { DOTFILES_NVIM_STEP = "mason" },
		fn = {
			exists = function()
				return 2
			end,
		},
		cmd = function(cmd)
			if cmd == "qa!" or cmd == "cq!" then
				exit = cmd
			else
				calls[#calls + 1] = cmd
			end
		end,
		wait = function(_, condition)
			return condition()
		end,
	}
	local real_stderr = io.stderr
	io.stderr = {
		write = function(_, text)
			stderr[#stderr + 1] = text
		end,
	}
	local ok, err = pcall(dofile, script)
	io.stderr = real_stderr
	_G.require = original_require
	assert(ok, err)
	return exit, table.concat(stderr), calls
end

local function check(name, condition, detail)
	if not condition then
		io.stderr:write("not ok: " .. name .. "\n" .. tostring(detail) .. "\n")
		os.exit(1)
	end
end

local function contains(list, value)
	for _, item in ipairs(list) do
		if item == value then
			return true
		end
	end
	return false
end

-- Everything installed: success, no warning.
local exit, err = run_mason({
	stylua = { installed = true },
	selene = { installed = true },
	["lua-language-server"] = { installed = true },
})
check("all installed succeeds", exit == "qa!" and err == "", err)
print("ok: Mason step succeeds when every package is installed")

-- selene unsupported on this platform: warn, do not install, still succeed.
local calls
exit, err, calls = run_mason({
	stylua = { installed = true },
	selene = { installed = false, parse_error = "PLATFORM_UNSUPPORTED" },
	["lua-language-server"] = { installed = false, install_ok = true },
})
check("unsupported platform is a warning", exit == "qa!", err)
check("warning printed", err:find("Warning: Mason package selene is not supported on this platform", 1, true), err)
check("unsupported package not installed", not contains(calls, "install selene"), table.concat(calls, ","))
check("missing supported package installed", contains(calls, "install lua-language-server"), table.concat(calls, ","))
check("MasonToolsInstallSync ran", contains(calls, "MasonToolsInstallSync"), table.concat(calls, ","))
print("ok: Mason step warns and succeeds for a platform-unsupported package")

-- A supported package that fails to install still fails, naming it.
exit, err = run_mason({
	stylua = { installed = false, install_ok = false },
	selene = { installed = false, parse_error = "PLATFORM_UNSUPPORTED" },
	["lua-language-server"] = { installed = true },
})
check("failed install fails", exit == "cq!", err)
check("failed package named", err:find("Mason packages not installed: stylua", 1, true), err)
print("ok: Mason step fails for a supported package that does not install")

-- Any other parse error (not a platform restriction) is still a failure.
exit, err = run_mason({
	stylua = { installed = true },
	selene = { installed = false, install_ok = false, parse_error = "unsupported schema" },
	["lua-language-server"] = { installed = true },
})
check("other parse error fails", exit == "cq!" and err:find("not installed: selene", 1, true), err)
check("other parse error has no platform warning", not err:find("Warning", 1, true), err)
print("ok: Mason step fails for packages unavailable for other reasons")

-- Unknown package names fail.
exit, err = run_mason({ stylua = { installed = true }, selene = { installed = true } })
check("unknown package fails", exit == "cq!" and err:find("lua-language-server (unknown package)", 1, true), err)
print("ok: Mason step fails for unknown packages")

-- Run the Tree-sitter step with parser "good" loadable and parser "broken"
-- never loadable, while Arborist reports every build as successful.
local function run_treesitter()
	local stderr, result, batches, now = {}, nil, 0, 0
	local stub_modules = {
		["config.treesitter-parsers"] = { "good", "broken" },
		["arborist.install"] = {
			is_installing = function()
				return false
			end,
			install_batch = function(_, callback)
				batches = batches + 1
				callback({})
			end,
		},
	}
	local original_require = require
	_G.require = function(name)
		return stub_modules[name] or original_require(name)
	end
	_G.vim = {
		env = { DOTFILES_NVIM_STEP = "treesitter" },
		uv = {
			now = function()
				return now
			end,
		},
		treesitter = {
			language = {
				inspect = function(lang)
					assert(lang == "good", "no parser for " .. lang)
				end,
			},
		},
		cmd = function(cmd)
			result = cmd
		end,
		-- Poll like vim.wait, advancing a fake clock, for at most 100 polls.
		wait = function(_, condition, interval)
			for _ = 1, 100 do
				if condition() then
					return true
				end
				now = now + interval
			end
			return false
		end,
	}
	local real_stderr = io.stderr
	io.stderr = {
		write = function(_, text)
			stderr[#stderr + 1] = text
		end,
	}
	local ok, load_err = pcall(dofile, script)
	io.stderr = real_stderr
	_G.require = original_require
	assert(ok, load_err)
	return result, table.concat(stderr), batches
end

local batches
exit, err, batches = run_treesitter()
check("unloadable parser fails", exit == "cq!", err)
check("unloadable parser named", err:find("Missing Tree-sitter parsers: broken", 1, true), err)
check("unloadable parser reason", err:find("successful build, but the parser does not load", 1, true), err)
check("unloadable parser built once", batches == 1, "install_batch calls: " .. batches)
print("ok: Tree-sitter step fails, without rebuilding, for a built parser that does not load")

-- Run the Lazy step: every plugin installed, go.nvim configured with tools
-- gopls and dlv. `executables` is the set vim.fn.executable() accepts ("go"
-- is added unless `no_go`), `go_env` maps `go env` names to their output and
-- install_all_sync() adds `installs` to the set. Returns the exit command,
-- stderr and the number of install_all_sync() calls.
local function run_lazy(executables, go_env, installs, no_go)
	local stderr, result, install_calls = {}, nil, 0
	if not no_go then
		executables.go = true
	end
	local stub_modules = {
		lazy = {
			sync = function() end,
		},
		["lazy.core.config"] = {
			plugins = {
				["go.nvim"] = { _ = { installed = true, tasks = {} } },
				["other.nvim"] = { _ = { installed = true, tasks = {} } },
			},
		},
		["go.install"] = {
			tools = { "gopls", "dlv" },
			install_all_sync = function()
				install_calls = install_calls + 1
				for _, path in ipairs(installs or {}) do
					executables[path] = true
				end
			end,
		},
	}
	package.loaded.lazy = stub_modules.lazy
	local original_require = require
	_G.require = function(name)
		return stub_modules[name] or original_require(name)
	end
	_G.vim = {
		env = { DOTFILES_NVIM_STEP = "lazy", HOME = "/home/user" },
		v = { shell_error = 0 },
		fn = {
			system = function(cmd)
				return (go_env[cmd[3]] or "") .. "\n"
			end,
			executable = function(path)
				return executables[path] and 1 or 0
			end,
		},
		trim = function(text)
			return (text:gsub("^%s+", ""):gsub("%s+$", ""))
		end,
		split = function(text, sep)
			local parts = {}
			for part in text:gmatch("[^" .. sep .. "]+") do
				parts[#parts + 1] = part
			end
			return parts
		end,
		cmd = function(cmd)
			result = cmd
		end,
	}
	local real_stderr = io.stderr
	io.stderr = {
		write = function(_, text)
			stderr[#stderr + 1] = text
		end,
	}
	local ok, load_err = pcall(dofile, script)
	io.stderr = real_stderr
	_G.require = original_require
	assert(ok, load_err)
	return result, table.concat(stderr), install_calls
end

local install_calls
exit, err = run_lazy({ gopls = true, ["/gobin/dlv"] = true }, { GOBIN = "/gobin" })
check("go tools on PATH or in GOBIN succeed", exit == "qa!" and err == "", err)
exit, err = run_lazy({ ["/gopath/bin/gopls"] = true, ["/gopath/bin/dlv"] = true }, { GOPATH = "/gopath:/other" })
check("go tools in the first GOPATH bin succeed", exit == "qa!" and err == "", err)
print("ok: Lazy step accepts go.nvim tools on PATH, in GOBIN or in GOPATH/bin")

exit, err = run_lazy({ gopls = true, ["/other/bin/dlv"] = true }, { GOPATH = "/gopath:/other" })
check("failed go tool build fails", exit == "cq!", err)
check("failed go tool named", err:find("go.nvim Go tools not installed: dlv", 1, true), err)
exit, err = run_lazy({ gopls = true }, {})
check("default go bin used", exit == "cq!" and err:find("not installed: dlv", 1, true), err)
exit = run_lazy({ gopls = true, ["/home/user/go/bin/dlv"] = true }, {})
check("default ~/go/bin accepted", exit == "qa!")
print("ok: Lazy step fails, naming them, when go.nvim's Go tools did not build")

exit, err, install_calls = run_lazy({ gopls = true }, { GOBIN = "/gobin" }, { "/gobin/dlv" })
check("missing go tool recovered", exit == "qa!" and err == "", err)
check("install_all_sync ran once", install_calls == 1, "install_all_sync calls: " .. install_calls)
exit, err, install_calls = run_lazy({ gopls = true }, { GOBIN = "/gobin" }, {})
check("unrecovered go tool fails", exit == "cq!" and err:find("go.nvim Go tools not installed: dlv", 1, true), err)
check("install_all_sync ran once before failing", install_calls == 1, "install_all_sync calls: " .. install_calls)
exit, err, install_calls = run_lazy({ gopls = true, dlv = true }, {})
check("no install when tools present", exit == "qa!" and install_calls == 0, err)
print("ok: Lazy step installs missing go.nvim tools once and fails only if still missing")

exit, err, install_calls = run_lazy({ gopls = true }, {}, { "dlv" }, true)
check("missing go fails", exit == "cq!" and err:find("go.nvim Go tools need `go` on PATH", 1, true), err)
check("missing go does not install", install_calls == 0, "install_all_sync calls: " .. install_calls)
print("ok: Lazy step fails clearly when go is not on PATH")

print("nvim-plugins Lua tests passed")
