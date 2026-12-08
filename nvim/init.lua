if vim.loader then
	vim.loader.enable()
end
vim.opt.termguicolors = true
vim.opt.shell = vim.fn.executable("/bin/zsh") == 1 and "/bin/zsh" or "/bin/sh"
require("basic")
-- require("vim._core.ui2").enable({})
local lazypath = vim.fn.stdpath("data") .. "/lazy/lazy.nvim"
if not (vim.uv or vim.loop).fs_stat(lazypath) then
	vim.fn.system({
		"git",
		"clone",
		"--filter=blob:none",
		"https://github.com/folke/lazy.nvim.git",
		"--branch=stable", -- latest stable release
		lazypath,
	})
end

vim.opt.runtimepath:prepend(lazypath)
vim.g.mapleader = ","
require("lazy").setup({
	spec = {
		-- import your plugins
		{ import = "plugins" },
	},
	-- automatically check for plugin updates
	checker = { enabled = true },
})
require("keys")
