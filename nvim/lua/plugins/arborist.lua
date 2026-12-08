return {
	"arborist-ts/arborist.nvim",
	lazy = false,
	priority = 100,
	config = function()
		require("arborist").setup({
			install_popular = true,
			-- Release Neovim builds have no wasmtime, so WASM builds are wasted work.
			prefer_wasm = false,
			update_cadence = "weekly",
			ensure_installed = require("config.treesitter-parsers"),
		})
	end,
}
