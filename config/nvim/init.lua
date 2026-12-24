---@diagnostic disable: lowercase-global
---@diagnostic disable: missing-fields
---@diagnostic disable: unused-local
---
-- skeleton comes from https://github.com/nvim-lua/kickstart.nvim/blob/5bdde24dfb353d365d908c5dd700f412ed2ffb17/init.lua
-- use `:verbose set foo` to see where option `foo` is set
-- use `:verbose map foo` to see where keybind `foo` is set
-- use `vim --startuptime vim.log +qall; cat vim.log` to profile startup
-- use `:lua =SOMETABLE` to pretty print it
-- use `<C-k>` in insert mode to debug what keys are called (use <C-k>\ to bypass tmux)
-- alternatively, <C-v>
-- use `:menu` to get an exhaustive list of mappings
-- use `:put =getcompletion('', 'command')` to get an exhaustive list of commands

dofile(vim.fn.stdpath('config') .. '/shared.lua')

local first_run = not vim.g.lazy_did_setup
local config_group = vim.api.nvim_create_augroup('dotfiles_config', { clear = true })

---- Options ----

-- misc
vim.opt.undofile = true
vim.opt.title = true      -- allows M-d to search for a file
vim.opt.titlestring = "%t%{&modified ? ' [+]' : ''}"
-- see `:help zo` for keybinds

-- folds
vim.opt.foldlevelstart = 4
vim.opt.foldminlines = 2
vim.opt.foldmethod = "expr"
vim.opt.foldexpr = "v:lua.vim.lsp.foldexpr()"

-- TODO: OSC 52 (`:h clipboard-osc52`)
vim.cmd.set('clipboard=unnamed')

-- disable some warnings
vim.g.loaded_node_provider = 0
vim.g.loaded_perl_provider = 0
vim.g.loaded_ruby_provider = 0

-- If this doesn't look right, try `:set termguicolors`.
-- SSH should be forwarding $COLORTERM, which sets it automatically, but some ssh servers block it unless you add `AcceptEnv COLORTERM`.
---- Autocommands ----

vim.api.nvim_create_autocmd('TextYankPost', {
	group = config_group,
	desc = 'Highlight when copying text',
	callback = function() vim.hl.on_yank() end,
})

vim.api.nvim_create_autocmd('VimResized', {
	group = config_group,
	desc = 'Automatically equalize windows on terminal size change',
	callback = function()
		for _, tabpage in ipairs(vim.api.nvim_list_tabpages()) do
			local window = vim.api.nvim_tabpage_get_win(tabpage)
			vim.api.nvim_win_call(window, function() vim.cmd.wincmd('=') end)
		end
	end,
})

---- Filetype options ----

local function indentgroup(lang, func)
	local group = vim.api.nvim_create_augroup(lang .. 'indent', { clear = true })
	vim.api.nvim_create_autocmd('FileType', {
		group = group,
		callback = function(event)
			if event.match == lang then
				func()
			end
		end
	})
end

-- only use this with `:lua`; otherwise use ~/.editorconfig
function hard_tabs(count)
	vim.bo.expandtab = false
	vim.bo.tabstop = count
	vim.bo.softtabstop = count
	vim.bo.shiftwidth = count
end

function spaces(count, global)
	local opt
	if global then
		opt = vim.opt
	else
		opt = vim.bo
	end
	opt.expandtab = true
	opt.tabstop = 8
	opt.softtabstop = count
	opt.shiftwidth = count
end

function length(count)
	vim.wo.colorcolumn = tostring(count)
end

indent_tab = hard_tabs
indent_space = spaces

-- llvm uses 2 spaces and llvm is the only c++ codebase i care about
-- indentgroup('cpp', function() spaces(2) end)

vim.opt.colorcolumn = "+1"
vim.api.nvim_create_autocmd({ 'BufEnter', 'FileType' }, {
	group = config_group,
	desc = 'Set the color column for the current file type',
	callback = function(args)
		local ft = vim.bo[args.buf].filetype
		local value
		if ft == 'markdown' then
			value = ''
		elseif ft == 'c' or ft == 'cpp' or ft == 'csh' then
			value = '132'
		else
			value = '+1'
		end
		for _, win in ipairs(vim.fn.win_findbuf(args.buf)) do
			vim.api.nvim_set_option_value('colorcolumn', value, { win = win })
		end
	end,
})
---- Keybinds ----

-- what does this do lol
-- vim.keymap.set('n', '<leader>q', vim.diagnostic.setloclist, { desc = 'Open diagnostic [Q]uickfix list' })
--
local function bind(binding, target, desc)
	vim.keymap.set({ 'n', 'v' }, binding, target, { desc = desc })
end

-- TODO: these don't work in visual mode
bind('<A-Left>', '<C-o>', 'Go back in history')
bind('<A-Right>', '<C-i>', 'Go forward in history')
bind('<X1Mouse>', '<C-o>', 'Go back in history')
bind('<X2Mouse>', '<C-i>', 'Go forward in history')

-- to insert newline without indentation, use `[ `

vim.keymap.set('n', '<leader>t', function()
	vim.cmd.wall()
	vim.cmd.make('test')
end, { desc = "Run `make test`" })
-- TODO: add ninja output to `errorformat` (see `:h efm-ignore`)

-- completion
vim.keymap.set('i', '<C-n>', '<C-x><C-o>', { desc = "Trigger omnicompletion" }) -- overwrites "complete keyword"
vim.keymap.set('i', '<C-c>', function()
	return vim.fn.pumvisible() and '<C-e>' or '<C-c>'
end, { expr = true, desc = "Cancel completion" }) -- overwrites "return to normal mode immediately"

vim.keymap.set('n', 'g>', function()
	vim.cmd('enew')
	vim.cmd("put = execute('messages')")
end, { desc = "View message history in a new searchable buffer" })

---- Commands ----

local config = vim.fn.stdpath("config") .. '/init.lua'
vim.api.nvim_create_user_command('EditConfig', function()
	vim.cmd.edit(vim.fn.fnameescape(config))
end, { desc = "edit Lua config", force = true })
vim.api.nvim_create_user_command('ReloadConfig', function()
	vim.cmd.source(vim.fn.fnameescape(config))
end, { desc = "reload Lua config", force = true })

vim.api.nvim_create_user_command('EditDailyJournal', function()
	local journal = vim.fn.expand('~/Documents/notes/journal/') .. os.date("%Y-%m-%d") .. '.md'
	vim.cmd.edit(vim.fn.fnameescape(journal))
end, { desc = "Open today's Obsidian daily journal", force = true })

vim.api.nvim_create_user_command('TrimWhitespace', function(info)
	local view = vim.fn.winsaveview()
	local range = '%'
	if info.range > 0 then
		range = info.line1 .. ',' .. info.line2
	end
	vim.cmd('keeppatterns ' .. range .. [[s/\s\+$//e]])
	vim.fn.winrestview(view)
end, { range = true, desc = "trim trailing spaces", force = true })

local function buffer_delete(args)
	if args.bang then
		vim.cmd 'bdelete!'
	else
		vim.cmd.bdelete()
	end
	for _, buf in ipairs(vim.api.nvim_list_bufs()) do
		if vim.api.nvim_buf_is_loaded(buf) and buf ~= vim.api.nvim_get_current_buf() then
			local name = vim.api.nvim_buf_get_name(buf)
			if name ~= '' then
				vim.cmd.balt(vim.fn.fnameescape(name))
				break
			end
		end
	end
	-- NOTE: does nothing if there is only one buffer open, i.e. `ga` will still go to the most recently closed buffer
end

vim.api.nvim_create_user_command('BufferDelete', buffer_delete,
	{ bang = true, desc = "like :bdelete but also updates the alternate file", force = true })

-- Show all highlights
vim.api.nvim_create_user_command('ShowHighlights', function()
	vim.cmd('source $VIMRUNTIME/syntax/hitest.vim')
end, { desc = "Show a list of all highlight groups", force = true })

-- autosave on cursor hold
local autosave_group = vim.api.nvim_create_augroup('dotfiles_autosave', { clear = false })
local function autosave_enable()
	local buf = vim.api.nvim_get_current_buf()
	local buf_name = vim.api.nvim_buf_get_name(buf)
	if buf_name == '' then
		error('AutoSave requires a named buffer')
	end
	if vim.bo[buf].buftype ~= '' then
		error('AutoSave requires a file buffer')
	end
	if #vim.api.nvim_get_autocmds({ group = autosave_group, buffer = buf }) > 0 then
		return
	end

	vim.notify("autosaving " .. vim.fn.fnamemodify(buf_name, ':~:.'))
	vim.api.nvim_create_autocmd("CursorHold", {
		group = autosave_group,
		desc = "Save " .. buf_name .. " on change",
		buffer = buf,
		callback = function()
			vim.api.nvim_buf_call(buf, function() vim.cmd "silent update" end)
		end
	})
end

vim.api.nvim_create_user_command('AutoSave', autosave_enable,
	{ desc = "Start saving each second on change", force = true })

local function autosave_disable()
	local buf = vim.api.nvim_get_current_buf()
	vim.api.nvim_clear_autocmds({ group = autosave_group, buffer = buf })
end

vim.api.nvim_create_user_command('AutoSaveDisable', autosave_disable,
	{ desc = "Stop autosaving", force = true })

-- abbreviations
-- https://vi.stackexchange.com/a/33221, plus hackery to only match at the start
local function abbrev(lhs, rhs)
	vim.keymap.set('ca', lhs, function()
		if vim.fn.getcmdtype() == ':' and string.find(vim.fn.getcmdline(), "^%s*" .. lhs .. "%s*$") then
			return rhs
		else
			return lhs
		end
	end, { expr = true })
end

abbrev('Q', 'quit')
abbrev('open', 'edit')
abbrev('o', 'edit')
abbrev('W', 'w')
abbrev('bc', 'BufferDelete')
abbrev('bc!', 'BufferDelete!')
abbrev('rm', 'Remove')
abbrev('mv', 'Rename')
abbrev('ec', 'EditConfig')
abbrev('Ec', 'EditConfig')
abbrev('as', 'AutoSave')
abbrev('health', 'checkhealth')
abbrev('lsp', 'LspInfo')
abbrev('tt', 'TrimWhitespace')
abbrev('j', 'EditDailyJournal')
abbrev('jj', 'JJDiffConflicts')

---- Plugins ----

vim.g['conjure#log#hud#ignore_low_priority'] = true
vim.g['conjure#log#hud#enabled'] = false
vim.g['conjure#mapping#doc_word'] = '<localleader>d'
vim.g['conjure#client#clojure#nrepl#connection#auto_repl#cmd'] = 'clojure -M:nrepl'

-- Plugin revisions live in lazy-lock.json. Use :Lazy update to refresh them or :Lazy restore to apply them.
-- Bootstrap lazy.nvim
if first_run then
	local lazypath = vim.fn.stdpath("data") .. "/lazy/lazy.nvim"
	local beautiful_mermaid_dir = vim.fn.expand("~/src/tools/nvim-beautiful-mermaid")
	vim.opt.rtp:prepend(lazypath)

	require("lazy").setup({
		{ "folke/neoconf.nvim",      config = true,                                      dependencies = { "neovim/nvim-lspconfig" } },
		{
			"folke/lazydev.nvim",
			ft = "lua",
			opts = {
				-- See the configuration section for more details
				-- Load luvit types when the `vim.uv` word is found
				library = { { path = "${3rd}/luv/library", words = { "vim%.uv" } } },
			}
		},
		'tpope/vim-obsession', -- session save/resume
		'numToStr/Comment.nvim',
		-- general picker
		{
			"ibhagwan/fzf-lua",
			dependencies = { 'nvim-mini/mini.icons' }
		},
		-- removes deprecation warnings
		{ 'kosayoda/nvim-lightbulb', commit = 'ffddd221ed561c2cca8b94e0608379033c5aa562' },
		'echasnovski/mini.nvim',                   -- toolbar, also icons
		"folke/which-key.nvim",                    -- spawns kak/hx-like popup
		'lewis6991/gitsigns.nvim',                 -- also does inline blame
		'tpope/vim-eunuch',                        -- file operations
		{
			'tpope/vim-fugitive',                    -- open url of commit under cursor
			dependencies = { "tpope/vim-rhubarb" }
		},
		{ "chrisgrieser/nvim-spider", lazy = true }, -- partial word movement
		{
			'vxpm/rust-expand-macro.nvim',
			lazy = true,
			ft = "rust",
			config = function()
				local expand_macro = require('rust-expand-macro').expand_macro
				vim.api.nvim_create_user_command('ExpandMacro', expand_macro,
					{ desc = "Expand macro recursively" })
			end
		},
		'neovim/nvim-lspconfig',
		{ 'jyn514/alabaster.nvim',    branch = 'dark' },
		{
			"saghen/blink.cmp",
			dependencies = { "rafamadriz/friendly-snippets" },
			version = "^1",
		},
		{
			'nvim-treesitter/nvim-treesitter',
			build = ':TSUpdate',
			branch = "main",
			lazy = false,
			dependencies = { 'nvim-treesitter/nvim-treesitter-textobjects', branch = 'main' }
		},
		'HiPhish/rainbow-delimiters.nvim',
		{ "julienvincent/nvim-paredit" },
		{ "kylechui/nvim-surround",    version = "^3.0.0" },
		{
			"folke/snacks.nvim",
			priority = 1000,
			opts = {
				image = { enabled = false, }
			}
		},
		{ 'brenoprata10/nvim-highlight-colors', opts = {} },
		{
			"MeanderingProgrammer/render-markdown.nvim",
			ft = "markdown",
			opts = {
				html = { comment = { conceal = false } },
				render_modes = { 'n', 'v', 'i', 'c', 't', 'x' },
				code = { border = 'thin' },
				checkbox = {
					checked = { scope_highlight = '@markup.strikethrough' },
				},
			}
		},
		{
			"chenxin-yan/footnote.nvim",
			ft = "markdown",
			opts = {
				keys = {
					n = {
						new_footnote = "",
						organize_footnotes = "",
						link_footnote = "",
					}
				}
			}
		},
		{
			'ymich9963/mdnotes.nvim',
			ft = "markdown",
			opts = {
				auto_list_renumber = false,
			},
		},
		{
			"3rd/image.nvim",
			config = function()
				local terminal_program = vim.env.TERM_PROGRAM
				if vim.env.TMUX then
					-- tmux identifies the pane as "tmux"; its session environment retains
					-- the latest attaching client's terminal through update-environment.
					local result = vim.system({ "tmux", "show-environment", "TERM_PROGRAM" },
						{ text = true }):wait()
					if result.code == 0 then
						terminal_program = result.stdout:match('^TERM_PROGRAM=([^\r\n]+)')
					end
				end
				local image_backend = terminal_program == "iTerm.app" and "sixel" or "kitty"
				require("image").setup({
					backend = image_backend,
					editor_only_render_when_focused = true,  -- Recommended for tmux
					integrations = { markdown = { enabled = false } },
				})
			end,
		},
		{
			"ruslan-kurchenko/nvim-beautiful-mermaid",
			dir = vim.fn.isdirectory(beautiful_mermaid_dir) == 1 and beautiful_mermaid_dir or nil,
			dependencies = { "3rd/image.nvim" },
			config = function()
				require("beautiful_mermaid").setup({
					mermaid = { options = { transparent = false } },
					render = { target = "float", format = "svg", backend = "image" },
				})
			end,
		},
		{
			"HakonHarnes/img-clip.nvim",
			event = "VeryLazy",
			keys = {
				-- TODO: check if we need to run `mkdir -p`
				{ "<leader>p", "<cmd>PasteImage<cr>", desc = "Paste image from system clipboard" },
				{ "<C-S-V>", "<cmd>PasteImage<cr>", mode = "i", desc = "Paste image from system clipboard" },
			},
		},
		{
			"michaelb/sniprun",
			branch = "master",
			lazy = true,
			opts = {
				selected_interpreters = { "Lua_nvim" },
				repl_enable = { "Clojure_fifo" },
			}
		},
		{
			"chomosuke/typst-preview.nvim",
			ft = 'typst',
			version = '~1.4',
			opts = {
				-- debug = true,
				-- dependencies_bin = {tinymist = 'tinymist'},
			},
		},
		'Olical/conjure',
		'rafikdraoui/jj-diffconflicts',
		{
			'mfussenegger/nvim-lint',
			config = function()
				require('lint').linters_by_ft = {
					markdown = { 'codespell' },
				}

				vim.api.nvim_create_autocmd({'BufWritePost', 'InsertLeave'}, {
					callback = function()
						require('lint').try_lint()
					end,
				})
			end,
		},
		{
			'Julian/lean.nvim',
			ft = 'lean',
			init = function()
				---@type lean.Config
				vim.g.lean_config = { -- see the manual for full configuration options
					mappings = true,
				}
			end,
		},
		--https://github.com/smoka7/hop.nvim  -- random access within file

		-- not going to bother setting this up until
		-- https://github.com/neovim/neovim/issues/24690 is fixed
		--https://github.com/amitds1997/remote-nvim.nvim
	}, { install = { missing = true }, rocks = { enabled = false } })
end

-- https://gitlab.com/HiPhish/rainbow-delimiters.nvim/-/issues/23
-- vim.g.rainbow_delimiters.query.rust = 'at-least-one-param'
--[[
(parameters
  "(" @delimiter
  (parameter)+
  ")" @delimiter @sentinel) @container
]]

require('nvim-surround').setup {}

local function set_spider(keybind, motion, desc)
	vim.keymap.set(
		{ "n", "o", "x" },
		keybind,
		"<cmd>lua require('spider').motion('" .. motion .. "')<CR>",
		{ desc = desc }
	)
end

set_spider('H', 'b', 'Move to previous sub word')
set_spider('L', 'w', 'Move to next sub word start')
-- set_spider('<A-l>', 'e', 'Move to next sub word end')

bind('<leader><Enter>', function()
	require('sniprun')
	vim.cmd('SnipRun')
end, 'Run code block on current line')

local paredit = require 'nvim-paredit'
paredit.setup {
	indent = { enabled = true },
	dragging = { auto_drag_pairs = false },
	keys = {
		["<leader>@"] = { paredit.unwrap.unwrap_form_under_cursor, "Splice sexp" },
		["<leader>o"] = { paredit.api.raise_form, "Raise form" },
		["<leader>O"] = { paredit.api.raise_element, "Raise element" },

		['se'] = { paredit.api.drag_element_forwards, "Drag element right" },
		['sE'] = { paredit.api.drag_element_backwards, "Drag element left" },
		['sp'] = { paredit.api.drag_pair_forwards, "Drag element pairs right" },
		['sP'] = { paredit.api.drag_pair_backwards, "Drag element pairs left" },
		['sf'] = { paredit.api.drag_form_forwards, "Drag form right" },
		['sF'] = { paredit.api.drag_form_backwards, "Drag form left" },
		["s)"] = { paredit.api.slurp_forwards, "Slurp forwards" },
		["s("] = { paredit.api.barf_backwards, "Barf backwards" },
		["S)"] = { paredit.api.barf_forwards, "Barf forwards" },
		["S("] = { paredit.api.slurp_backwards, "Slurp backwards" },
		['B'] = false,
		['E'] = false,
		['W'] = false,
		['('] = {
			paredit.api.move_to_prev_element_head,
			"Jump to previous element head",
			repeatable = false,
			mode = { "n", 'x', 'o', 'v' },
		},
		[')'] = {
			paredit.api.move_to_next_element_tail,
			"Jump to next element tail",
			repeatable = false,
			mode = { "n", 'x', 'o', 'v' },
		},
		["{"] = {
			paredit.api.move_to_parent_form_start,
			"Jump to parent form's head",
			repeatable = false,
			mode = { "n", "x", 'o', "v" },
		},
		["}"] = {
			paredit.api.move_to_parent_form_end,
			"Jump to parent form's tail",
			repeatable = false,
			mode = { "n", "x", 'o', "v" },
		},
		['gE'] = false,
		["gb"] = {
			paredit.api.move_to_prev_element_tail,
			"Jump to previous element tail",
			repeatable = false,
			mode = { "n", "x", "o", "v" },
		},
		["gw"] = {
			paredit.api.move_to_next_element_head,
			"Jump to next element head",
			repeatable = false,
			mode = { "n", "x", "o", "v" },
		},
		['T'] = false,
		['gF'] = {
			paredit.api.move_to_top_level_form_head,
			"Jump to top level form's head",
			repeatable = false,
			mode = { "n", "x", 'o', "v" },
		},
	}
}

require('blink.cmp').setup {
	cmdline = {
		completion = {
			menu = { auto_show = true, },
		},
		keymap = {
			['<Left>'] = false,
			['<Right>'] = false,
			['<C-f>'] = { 'select_and_accept', 'fallback' },
			['<C-y>'] = { 'accept_and_enter', 'fallback' },
			['<C-Enter>'] = { 'accept_and_enter', 'fallback' },
		},
	},
	completion = {
		keyword = { range = 'full' },
		list = { selection = { preselect = false } },
		menu = {
			auto_show = function(ctx)
				return ctx.get_bounds('prefix').length >= 3
			end,
		},
	},
	fuzzy = { implementation = "lua" },
	-- See https://github.com/rafamadriz/friendly-snippets/tree/main/snippets for a list of
	-- snippets
	keymap = {
		['<C-k>'] = false,
		['<Tab>'] = { 'select_and_accept', 'fallback' },
		['<Enter>'] = { 'snippet_forward', 'fallback' },
		['<C-c>'] = { 'cancel', 'hide_signature', 'fallback' },
		['<C-n>'] = { 'show', 'select_next', 'fallback' },
	},
	signature = {
		enabled = true,
		window = { show_documentation = false, }
	},
	sources = {
		-- this breaks horribly :(
		--default = { 'lsp', 'omni', 'snippets', 'path', 'buffer' },
	},
}

-- hm, maybe https://github.com/Saecki/crates.nvim/wiki/Documentation-v0.7.1 ?
-- ok actually wtf lol https://github.com/mrcjkb/rustaceanvim?tab=readme-ov-file#books-usage--features
-- https://github.com/jmbuhr/otter.nvim looks based as hell omg
-- https://github.com/hrsh7th/cmp-path seems good
-- https://github.com/petertriho/cmp-git looks nice, but i thought gitsigns did that already?
-- hm, could do https://github.com/ray-x/cmp-treesitter instead of 'buffer'. or https://github.com/hrsh7th/cmp-nvim-lsp-document-symbol

---- Treesitter ---

local function ts(binds)
	local selections = {}
	local swaps = {
		swap_next = {},
		swap_previous = {},
	}
	local moves = {
		goto_next_start = {},
		goto_next_end = {},
		goto_previous_start = {},
		goto_previous_end = {},
	}
	for bind, query in pairs(binds) do
		if type(query) ~= 'table' then
			query = { capture = query, group = 'textobjects' }
		end
		local inner = vim.deepcopy(query)
		local outer = vim.deepcopy(query)
		inner.kind = 'inner'
		outer.kind = 'outer'
		local upper = string.upper(bind)
		if upper == bind then
			if bind == ';' then
				upper = ':'
			elseif bind == '=' then
				upper = '+'
			else
				error("don't know how to bind moves for" .. bind)
			end
		end

		selections['a' .. bind] = outer
		selections['i' .. bind] = inner
		swaps.swap_next['s' .. bind] = inner
		swaps.swap_previous['s' .. upper] = inner
		swaps.swap_next['S' .. bind] = outer
		swaps.swap_previous['S' .. upper] = outer
		moves.goto_next_start[']' .. bind] = outer
		moves.goto_next_end[']' .. upper] = outer
		moves.goto_previous_start['[' .. bind] = outer
		moves.goto_previous_end['[' .. upper] = outer
	end
	return { selections = selections, swaps = swaps, moves = moves }
end

local function bind_ts(capture_associations, keymap_opts)
	local select = require 'nvim-treesitter-textobjects.select'
	local swap = require 'nvim-treesitter-textobjects.swap'
	local move = require 'nvim-treesitter-textobjects.move'

	local swaps = capture_associations.swaps or {}
	local moves = capture_associations.moves or {}

	local meta = {
		["Select"] = {
			bindings = capture_associations.selections or {},
			func = select.select_textobject,
			modes = { 'x', 'o' },
		},
		["Swap next"] = {
			bindings = swaps.swap_next,
			func = swap.swap_next,
			modes = 'n',
		},
		["Swap previous"] = {
			bindings = swaps.swap_previous,
			func = swap.swap_previous,
			modes = 'n',
		},
		["Next start"] = {
			bindings = moves.goto_next_start,
			func = move.goto_next_start,
			modes = { 'n', 'x', 'o' },
		},
		["Next end"] = {
			bindings = moves.goto_next_end,
			func = move.goto_next_end,
			modes = { 'n', 'x', 'o' },
		},
		["Previous start"] = {
			bindings = moves.goto_previous_start,
			func = move.goto_previous_start,
			modes = { 'n', 'x', 'o' },
		},
		["Previous end"] = {
			bindings = moves.goto_previous_end,
			func = move.goto_previous_end,
			modes = { 'n', 'x', 'o' },
		},
	}

	for desc, spec in pairs(meta) do
		for binding, query in pairs(spec.bindings) do
			local name, group
			if type(query) ~= 'table' then
				name = query
				group = 'textobjects'
			else
				group = query.group
				if group == 'textobjects' and not query.no_suffix then
					name = '@' .. query.capture .. '.' .. query.kind
				else
					name = '@' .. query.capture
				end
			end
			local opts = vim.tbl_extend('force', keymap_opts or {}, { desc = desc .. ' ' .. name })
			vim.keymap.set(spec.modes, binding, function()
				spec.func(name, group)
			end, opts)
		end
	end
end

local treesitter = require('nvim-treesitter')
local available_treesitter_languages = treesitter.get_available()
local function treesitter_parser_installed(lang)
	return #vim.api.nvim_get_runtime_file('parser/' .. lang .. '.*', false) > 0
end

vim.api.nvim_create_autocmd('FileType', {
	group = config_group,
	pattern = '*',
	callback = function(args)
		local lang = vim.treesitter.language.get_lang(args.match)
		if not lang then return end

		local function start_treesitter()
			-- Installation may outlive this buffer's loaded state or language.
			if not vim.api.nvim_buf_is_loaded(args.buf)
					or vim.treesitter.language.get_lang(vim.bo[args.buf].filetype) ~= lang then
				return
			end
			if vim.treesitter.language.add(lang) then
				vim.treesitter.start(args.buf, lang)
			end
		end

		if lang == 'markdown' and not treesitter_parser_installed('markdown_inline') then
			treesitter.install({ 'markdown', 'markdown_inline' }):await(start_treesitter)
		elseif treesitter_parser_installed(lang) then
			start_treesitter()
		elseif vim.tbl_contains(available_treesitter_languages, lang) then
			treesitter.install(lang):await(start_treesitter)
		end
	end,
})

require('nvim-treesitter-textobjects').setup {
	select = { lookahead = true, },
	move = { set_jumps = true },
}

-- https://github.com/nvim-treesitter/nvim-treesitter-textobjects#built-in-textobjects
local captures = ts {
	f = 'function',
	c = 'call',
	l = 'loop',
	r = 'return',
	['='] = 'assignment',
	p = 'parameter',
	i = 'conditional', -- mnemonic: "If"
	h = 'statement',  -- mnemonic: "left of line" (same as 'h' in normal mode)
	[';'] = 'comment',
	b = 'block',
	x = 'regex',
	k = "class",
	-- https://github.com/nvim-treesitter/nvim-treesitter/blob/main/queries/lua/locals.scm
	s = { capture = 'local.scope', group = 'locals' },
	v = { capture = 'local.definition.var', group = 'locals' },
	z = { capture = 'fold', group = 'folds' },
}
captures.swaps.swap_previous["<A-k>"] = "@parameter.inner"
captures.swaps.swap_next["<A-j>"] = "@parameter.inner"
captures.swaps.swap_previous["<A-Up>"] = "@statement.outer"
captures.swaps.swap_next["<A-Down>"] = "@statement.outer"
captures.selections["in"] = "@number.inner"
captures.moves.goto_next_start["]n"] = "@number.inner"
captures.moves.goto_previous_start["[n"] = "@number.inner"

--captures.swaps.swap_next["<leader>p"] = "@parameter.inner"
--captures.swaps.swap_previous["<leader>P"] = "@parameter.inner"

bind_ts(captures)

local ts_repeat_move = require "nvim-treesitter-textobjects.repeatable_move"
vim.keymap.set({ "n", "x", "o" }, ";", ts_repeat_move.repeat_last_move_next)
vim.keymap.set({ "n", "x", "o" }, ",", ts_repeat_move.repeat_last_move_previous)

---- Comments ----

require('Comment').setup {
	mappings = {
		basic = false,
		extra = false,
	}
}
local ft_comment = require 'Comment.ft'
ft_comment.set('dl', ft_comment.get('c'))
ft_comment.set('flix', ft_comment.get('c'))
ft_comment.set('rhombus', ft_comment.get('c'))

local comment_api = require 'Comment.api'
vim.keymap.set({ 'n', 'i' }, '<C-_>', comment_api.toggle.linewise.current, { desc = "Toggle comment" })
vim.keymap.set('n', '<C-c>', comment_api.toggle.linewise.current, { desc = "Toggle comment" })
-- TODO: find a way to only comment out the selected region
-- using blockwise comments doesn't work in all filetypes
vim.keymap.set('v', '<C-_>', '<Plug>(comment_toggle_linewise_visual)')
vim.keymap.set('v', '<C-c>', '<Plug>(comment_toggle_linewise_visual)')

vim.api.nvim_create_user_command('MoveCommentUp', function(info)
	local view = vim.fn.winsaveview()

	local prefix, suffix = vim.bo.commentstring:match('^(.-)%%s(.-)$')
	if not prefix or prefix == '' then return end

	local buf = vim.api.nvim_get_current_buf()
	local parser = vim.treesitter.get_parser(buf, nil, { error = false })
	if parser then
		-- Inspection reads highlight captures; refresh them after edits, including injections.
		parser:parse({ math.max(info.line1 - 2, 0), 0, info.line2, 0 })
	end
	local function classification_at(row, col)
		local highlights = vim.inspect_pos(buf, row, col, {
			extmarks = false, semantic_tokens = false,
		})
		local groups = #highlights.treesitter > 0 and highlights.treesitter or highlights.syntax
		local is_comment, is_string = false, false
		for _, group in ipairs(groups) do
			if group.capture then
				is_comment = is_comment or group.capture == 'comment' or group.capture:match('^comment%.') ~= nil
				is_string = is_string or group.capture == 'string' or group.capture:match('^string%.') ~= nil
			else
				local names = (group.hl_group .. ' ' .. group.hl_group_link):lower()
				is_comment = is_comment or names:find('comment', 1, true) ~= nil
				is_string = is_string or names:find('string', 1, true) ~= nil
			end
		end
		return is_comment, is_string, #groups > 0
	end
	local changes = {}
	for line_number = info.line2, info.line1, -1 do
		local line = vim.api.nvim_buf_get_lines(buf, line_number - 1, line_number, false)[1]
		local comment_start = line:find(prefix, 1, true)
		if comment_start and line_number > 1 then
			local previous = vim.api.nvim_buf_get_lines(buf, line_number - 2, line_number - 1, false)[1]
			local in_comment, in_string = classification_at(line_number - 2, #previous)
			-- Moving above a closer would insert into the region spanning this newline.
			-- Inspect the preceding EOL, not an opener at the start of this line.
			if in_comment or in_string then comment_start = nil end
		end
		while comment_start do
			local is_comment, _, classified = classification_at(line_number - 1, comment_start - 1)
			-- Without a native classification, preserve commentstring-only usage.
			-- This fallback cannot distinguish a comment marker from one in a string.
			if not classified or is_comment then break end
			comment_start = line:find(prefix, comment_start + #prefix, true)
		end
		if comment_start then
			local body = line:sub(1, comment_start - 1):gsub('%s+$', '')
			local comment = line:sub(comment_start)
			local suffix_end
			if suffix == '' then
				suffix_end = #comment
			else
				local suffix_start = comment:find(suffix, 1, true)
				if suffix_start then suffix_end = suffix_start + #suffix - 1 end
			end
			local comment_ends_line = suffix_end and not comment:sub(suffix_end + 1):find('%S')
			if body:find('%S') and comment_ends_line then
				local indent = line:match('^%s*')
				table.insert(changes, { line_number = line_number, lines = { indent .. comment, body } })
			end
		end
	end

	-- Classify the original range before changing any parser or syntax positions.
	for _, change in ipairs(changes) do
		vim.api.nvim_buf_set_lines(buf, change.line_number - 1, change.line_number, false, change.lines)
	end
	vim.fn.winrestview(view)
end, { range = true, desc = "Move comment to line above", force = true })

bind('gqk', ":MoveCommentUp<CR>", 'Move comment to line above')

---- Pickers ----

local pickers = require 'fzf-lua'
if first_run then
	pickers.register_ui_select()
end

pickers.setup {
	defaults = {
		file_icons = "mini",
		-- breaks horribly on rust :(
		-- https://github.com/ibhagwan/fzf-lua/issues/2392#issuecomment-3418641875
		--path_shorten = 2,
		winopts = {
			preview = {
				delay = 150,
				winopts = {
					wrap = true,
					-- https://github.com/ibhagwan/fzf-lua/issues/2518#issuecomment-3764040980
					--tabstop = 2,
				}
			}
		},
	},
	files = {
		-- file_icons = false,
		rg_opts = [[--color=never --files -g "!.git" -g "!.jj" -g "!src/llvm-project" -g "!src/tools/rustc-perf"]],
		fd_opts = [[--color=never --type f --type l --exclude .git --exclude .jj --exclude src/llvm-project --exclude src/tools/rustc-perf]],
	},
	git = {
		files = {
			git_icons = false,
		}
	},
	oldfiles = {
		include_current_session = true,
		-- stat_file = false,  -- startup times
	}
}

-- vim.keymap.set('i', '<tab>', function() pickers.complete_path() end)

vim.keymap.set('n', '<leader>b', function()
	pickers.buffers({
		winopts = { title = "Buffers" },
	})
end, { desc = "Open buffer picker" })

vim.keymap.set('n', '<leader>f', function()
	local cwd = vim.fs.root(0, { "Cargo.toml", ".git" }) or vim.fn.expand('%:p:h')
	local is_git_dir = vim.system({ 'git', 'rev-parse', '--is-inside-work-tree' },
		{ text = true, cwd = cwd }):wait().code == 0
	local files
	if is_git_dir then
		files = "git_files;oldfiles;files"
	else
		files = "oldfiles;files"
	end
	pickers.combine({
		pickers = files,
		winopts = { title = "Files" },
		cwd = cwd,
	})
end, { desc = "Open '''smart''' fuzzy file picker" })

vim.keymap.set('n', '<leader><C-f>', function()
	pickers.git_files({ winopts = { title = "All tracked files" } })
end, { desc = "Open file picker (all tracked files)" })

vim.keymap.set('n', '<leader><A-f>', function()
	pickers.files({ no_ignore = true, no_ignore_parent = true, hidden = true })
end, { desc = "Open file picker (include ignored)" })

vim.keymap.set('n', '<leader>F', pickers.history, { desc = "Open file picker (all files ever opened)" })

vim.keymap.set('n', '<leader>/', function()
	pickers.grep()
end, { desc = "Search in working dir" })
-- pickers.live_grep({prompt_title = "Live Search"})

vim.keymap.set('n', '<leader><C-_>', function()
	pickers.grep({ cwd = vim.fs.root(0, { "Cargo.toml", ".git" }) })
end, { desc = "Search current package or workspace" })

vim.keymap.set('n', '<leader>g', function()
	pickers.git_status({ prompt = "Changed Files" })
end, { desc = "Changed files" })
bind('<leader>k', pickers.keymaps, 'Show all active keybindings')
bind('<leader>j', pickers.jumps, 'Show browsing history')
bind('<leader>u', pickers.undotree, 'Show edit history')
bind('<leader>m', pickers.marks, 'Show marks')
bind('<leader>z', pickers.zoxide, 'Jump to directory')

bind('gqd', function()
	local filename = vim.api.nvim_buf_get_name(0)
	-- x.py marks the Rust checkout, unlike a compiler crate's Cargo.toml.
	local root = filename ~= '' and vim.fs.root(filename, 'x.py')
	local compiler = root and vim.fs.joinpath(root, 'compiler')
	if not compiler or vim.fn.isdirectory(compiler) == 0 then
		vim.notify("gqd: buffer is not in a Rust checkout with a compiler directory", vim.log.levels.ERROR)
		return
	end
	local query = vim.fn.expand("<cword>")
	pickers.live_grep({
		search = '('
				.. [[(providers|queries|hooks)\.]] .. query .. ' ='
				.. '|^\\s*' .. query .. [[(,|: ([a-z_:,]+$|\|.*\|))]]
				.. '|Providers .* ' .. query
				.. ')',
		cwd = compiler,
		no_esc = true,
		rg_opts = '--case-sensitive -g "!rustc_span/src/symbol.rs"'
				.. ' --column --no-heading --line-number --color=always --max-columns=4096',
	})
end, 'Goto rustc_query definition')

require("nvim-lightbulb").setup({
	autocmd = { enabled = true }
})

---- UI ----

local function set_mumps_highlights()
	vim.api.nvim_set_hl(0, 'mumpsCommand', { link = 'Special' })
	vim.api.nvim_set_hl(0, 'mumpsZCommand', { link = 'Special' })
end

vim.api.nvim_create_autocmd("ColorScheme", {
	group = config_group,
	callback = set_mumps_highlights,
})

vim.cmd.colorscheme 'alabaster-black'

-- try Meslo on macOS; look for "use different font for non-ascii glyphs" in iTerm settings
require('mini.icons').setup {
	-- style = 'ascii',
}
local MiniStatusline = require 'mini.statusline'
MiniStatusline.setup {
	content = {
		active = function()
			local git         = MiniStatusline.section_git({ trunc_width = 40 })
			local diff        = MiniStatusline.section_diff({ trunc_width = 75 })
			local diagnostics = MiniStatusline.section_diagnostics({ trunc_width = 75 })
			local lsp         = MiniStatusline.section_lsp({ trunc_width = 75 })
			-- always use relative filepath, to make it easier to notice when editing a file not in the LSP workspace
			local filename    = '%f%m%r'
			local fileinfo    = MiniStatusline.section_fileinfo({ trunc_width = 120 })

			local location    = vim.fn.line('.') .. ':' .. vim.fn.virtcol('.')
			local session     = vim.fn.ObsessionStatus('⏵', '⏸')

			return MiniStatusline.combine_groups({
				{ hl = 'Normal',  strings = { filename } },
				{ hl = 'Conceal', strings = { git, diff, diagnostics, lsp, session } },
				'%<', -- Mark general truncate point
				'%=', -- End left alignment
				{ hl = 'Conceal', strings = { fileinfo, location } },
			})
		end
	}
}
if first_run then
	local wk = require('which-key')
	wk.setup({
		preset = 'helix',
		delay = 150,
		icons = { mappings = false },
		triggers = {
			{ "<auto>",        mode = "nixsotc" },
			-- { "<auto>", mode = "nxso" },
			{ "<localleader>", mode = { 'n', 'v' } },
			-- override default 's' binding so we see swaps sooner
			{ "s",             mode = { 'n' } },
		}
	})
	wk.add({
		{ '[',             group = "Previous object" },
		{ ']',             group = "Next object" },
	})
end

require('rainbow-delimiters.setup') {
	highlight = {
		'RainbowDelimiterYellow',
		'RainbowDelimiterOrange',
		'RainbowDelimiterViolet',
		'Label',
		'RainbowDelimiterGreen',
	},
}

local gitsigns = require('gitsigns')
gitsigns.setup({
	current_line_blame = true,
	signs = {
		add = { text = '+' },
		change = { text = '~' },
		delete = { text = '_' },
		topdelete = { text = '‾' },
		changedelete = { text = '~' },
	}
})

bind('<leader>h', gitsigns.blame_line, 'Show blame for current line ([h]istory)')
bind('<leader>o', function() vim.cmd(".GBrowse") end, "open commit under cursor")

---- LSP ----

-- https://snippets.bentasker.co.uk/posts/lua/trim-whitespace-from-end-of-string.html
local function rtrim(s)
  return s:match'^(.*%S)%s*$' or ''
end
require('vim.lsp.log').set_format_func(function(val)
	if type(val) == "string" then return rtrim(val) end
	return vim.inspect(val)
end)
vim.diagnostic.config({ underline = true })

-- Delete some built-in bindings that conflict.
for _, k in ipairs({ 'grr', 'grn', 'grt', 'gri', 'gra', 'gcc' }) do
	vim.cmd('silent! nunmap ' .. k)
end

vim.keymap.set('n', 'gd', '<C-]>', { desc = "Goto definition" })
vim.keymap.set('n', 'gD', function() vim.lsp.buf.declaration() end, { desc = "Goto declaration" })
vim.keymap.set('n', 'gr', pickers.lsp_references, { desc = "Find references" })
vim.keymap.set('n', 'gy', pickers.lsp_typedefs, { desc = "Goto type definition" })
vim.keymap.set('n', 'gi', pickers.lsp_implementations, { desc = "Goto type implementation" })
vim.keymap.set('n', '<leader>.', vim.lsp.buf.code_action, { desc = "LSP code action" })
vim.keymap.set('n', '<leader>r', vim.lsp.buf.rename, { desc = "Rename symbol" })
vim.keymap.set('n', '<leader>s', pickers.lsp_document_symbols, { desc = "Show symbols in the current buffer" })
vim.keymap.set('n', '<leader>S', pickers.lsp_workspace_symbols, { desc = "Show all symbols in the workspace" })
vim.keymap.set('n', '<leader>q', pickers.quickfix, { desc = "Show quickfixes" })
vim.keymap.set('n', '<leader>d', pickers.lsp_document_diagnostics, { desc = "Show document diagnostics" })
vim.keymap.set('n', '<leader>D', pickers.lsp_workspace_diagnostics, { desc = "Show workspace diagnostics (all)" })
vim.keymap.set('n', '<leader>e', vim.diagnostic.open_float, { desc = "Show details for errors on the current line" })
vim.keymap.set({ 'n', 'v' }, 'g=', vim.lsp.buf.format, { desc = "Format whole file" })

-- only really supported by the rust LSP
vim.keymap.set('n', 'gc', pickers.lsp_incoming_calls, { desc = "Show incoming calls" })
vim.keymap.set('n', 'gC', pickers.lsp_outgoing_calls, { desc = "Show outgoing calls" })

-- use K for hover

-- from `:h lspattach` and https://sbulav.github.io/til/til-neovim-highlight-references/
local lsp_document_highlight = vim.api.nvim_create_augroup("lsp_document_highlight", { clear = true })
local lsp_attach = vim.api.nvim_create_augroup("lsp_attach", { clear = true })
vim.api.nvim_create_autocmd("LspAttach", {
	group = lsp_attach,
	callback = function(args)
		local bufnr = args.buf
		local client = vim.lsp.get_client_by_id(args.data.client_id)
		if not client then return end
		-- Server capabilities spec:
		-- https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#serverCapabilities
		if client.server_capabilities.documentHighlightProvider then
			vim.api.nvim_clear_autocmds { buffer = bufnr, group = lsp_document_highlight }
			vim.api.nvim_create_autocmd({ "CursorHold", "CursorHoldI" }, {
				callback = vim.lsp.buf.document_highlight,
				buffer = bufnr,
				group = lsp_document_highlight,
				desc = "Document Highlight",
			})
			vim.api.nvim_create_autocmd({ "CursorMoved", "CursorMovedI" }, {
				callback = vim.lsp.buf.clear_references,
				buffer = bufnr,
				group = lsp_document_highlight,
				desc = "Clear All the References",
			})
		end
		if client.server_capabilities.codeLensProvider then
			vim.keymap.set('n', '<leader>L', vim.lsp.codelens.run, { desc = "Run codelens", buffer = bufnr })
			vim.lsp.codelens.enable(true, { bufnr = bufnr })
		end
	end
})

---- specific LSPs ----

vim.lsp.config('rhombus', {
	cmd = { "racket", "-l", "racket-langserver" },
	filetypes = { "rhombus" },
	root_dir = function(buf, on_dir)
		on_dir(vim.fs.dirname(vim.api.nvim_buf_get_name(buf)))
	end,
	settings = {},
})

vim.lsp.config('flix', {
	cmd = { "flix", "lsp" },
	filetypes = { "flix" },
	root_dir = function(buf, on_dir)
		local filename = vim.api.nvim_buf_get_name(buf)
		local marker = vim.fs.find({ "flix.toml", "flix.jar" }, { path = filename, upward = true })[1]
		on_dir(marker and vim.fs.dirname(marker) or vim.fs.dirname(filename))
	end,
	settings = {},
	on_attach = function(client, _)
		client.commands["flix.runMain"] = function(_, _)
			vim.cmd.enew()
			vim.fn.jobstart("flix run", { term = true, cwd = client.root_dir })
		end
	end,
})

vim.lsp.config('powershell_es', {
	bundle_path = vim.fn.expand('~/.local/lib/PowerShellEditorServices'),
})
vim.lsp.config('perlnavigator', {
	settings = {
		perlnavigator = {
			perlcriticEnabled = false,
		}
	}
})

vim.lsp.config('oxlint', {
	root_dir = function(buf, on_dir)
		local dir = vim.fs.root(buf, { 'package.json', 'tsconfig.json' }) -- order matters
		if dir then on_dir(dir) end
	end,
})

vim.lsp.config('tinymist', {
	cmd = { "tinymist" },
	filetypes = { "typst" },
	settings = {
		formatterMode = "typstfmt",
		lint = { enabled = true },
	}
})

vim.lsp.config('ltex_plus', {
	filetypes = { 'markdown' },
	settings = {
		ltex = {
			language = 'en-US',
			disabledRules = {
				['en-US'] = {
					'MORFOLOGIK_RULE_EN_US', 'UPPERCASE_SENTENCE_START', 'COMMA_COMPOUND_SENTENCE_2', 'COMMA_COMPOUND_SENTENCE',
					'A_INSTALL', 'SENT_START_CONJUNCTIVE_LINKING_ADVERB_COMMA', 'ENGLISH_WORD_REPEAT_BEGINNING_RULE',
					'RB_RB_COMMA', 'RIGHT_OVER',
				}
			}
		}
	}
})

local enabled_lsps = {
	'clangd', 'rust_analyzer', 'lua_ls', 'jsonls', 'bashls', 'pylsp', 'ts_ls', 'gopls', 'ltex_plus',
	'clojure_lsp', 'cssls', 'flix', 'markdown_oxide', 'oxlint', 'perlnavigator', 'powershell_es', 'rhombus', 'tinymist',
}
for _, lsp in ipairs(enabled_lsps) do
	if not first_run then vim.lsp.enable(lsp, false) end
	vim.lsp.enable(lsp)
end

---- Filetypes ----

vim.filetype.add { extension = {
	m    = 'mumps',
	ua   = 'uiua',
	rhm  = 'rhombus',
	flix = 'flix',
	ebnf = 'ebnf',
	pet  = 'petal'
} }

vim.api.nvim_create_autocmd("FileType", {
	group = config_group,
	callback = function()
		local ft = vim.bo.filetype
		if ft == "uiua" then
			vim.bo.commentstring = '#%s'
		elseif ft == "rhombus" then
			vim.bo.commentstring = '//%s'
		elseif ft == "mumps" then
			vim.bo.commentstring = ';%s'
			set_mumps_highlights()
		elseif ft == "petal" then
			vim.bo.commentstring = "//%s"
		end
	end
})

vim.api.nvim_create_autocmd("FileType", {
	group = config_group,
	pattern = "typst",
	callback = function(opts)
		if vim.fs.basename(opts.file) == "main.typ" then
			vim.cmd.TypstPreview("slide")
		end
	end
})

vim.api.nvim_create_autocmd("FileType", {
	group = config_group,
	pattern = "markdown",
	callback = function(args)
		bind_ts(ts {
			h = 'class', -- no clue why TS calls headers "classes" but sure whatever
			c = 'code_cell',
			-- why is this inconsistent with locals :((
			v = { capture = 'variable', group = 'textobjects', no_suffix = true, },
		}, { buffer = args.buf })
		-- match obsidian bindings
		vim.keymap.set({ 'n', 'v' }, '<C-b>', ":Mdn formatting strong_toggle<CR>", { desc = 'Toggle bold', buffer = true })
		vim.keymap.set({ 'n', 'v' }, '<C-p>', ":Mdn formatting emphasis_toggle<CR>",
			{ desc = 'Toggle italics', buffer = true })
		vim.keymap.set({ 'n', 'v' }, '<C-l>', ":Mdn formatting task_list_toggle<CR>",
			{ desc = 'Toggle checkbox', buffer = true })
		vim.keymap.set({ 'n', 'v' }, '<C-`>', ":Mdn formatting inline_code_toggle<CR>",
			{ desc = 'Toggle inline code', buffer = true })
		vim.keymap.set({ 'n', 'v' }, '<C-S-K>', ":Mdn inline_link toggle<CR>", { desc = 'Toggle link', buffer = true })
		vim.keymap.set({ 'n', 'v' }, '<leader>t', ":Mdn toc generate<CR>",
			{ desc = 'Generate table of contents', buffer = true })

		-- <C-f> to create a footnote

		local snippet = '```${1:}\n${2:body}${0}\n```'
		vim.keymap.set({ 'n', 'v', 'i' }, '<C-\'>', function()
			vim.snippet.expand(snippet)
		end, { desc = 'Create code block', buffer = true })
	end
})

---- Rust-specific config ----
vim.lsp.config('rust_analyzer', {
	on_attach = function(client, bufnr)
		if bufnr > 0 then
			local win = vim.fn.bufwinid(bufnr)
			if win >= 0 then vim.lsp.foldclose('imports', win) end
			vim.lsp.inlay_hint.enable(true, { bufnr = bufnr })
		end
	end,
})

---- Session and meta config ----

-- begin saving session immediately on startup
if vim.fn.ObsessionStatus('a') ~= 'a'
	and not vim.uv.fs_stat('.session.vim')
	and vim.fn.filewritable('.') == 2
then
	vim.cmd.Obsess('.session.vim')
end
