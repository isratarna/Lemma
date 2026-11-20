# Competitors

Week 0 research for Marginalia. Checked November 2026. Prices are USD list prices and change often; many figures come from third-party listings because vendor pages blocked automated reads. Anything marked **(?)** is uncertain and should be re-checked before it goes in a public README or pitch.

## Summary table

Key: **Yes**, **Partial**, **No**, **?** = could not confirm.

| Product | What it does | Ingests slides/PDF? | Citations to source? | Past-paper analysis? | Verified maths? | Margin / ink notes? | AI feedback on the user's own notes? | Pricing (Nov 2026) | MCP / bring-your-own-AI |
|---|---|---|---|---|---|---|---|---|---|
| **Gemini Notebook** (was NotebookLM; renamed July 2026) | Source-grounded chat, summaries, audio overviews, quizzes and flashcards over uploaded sources | Yes (PDF, Slides, Docs, web, video) | Yes, inline citations to passages | No | Partial: from July 2026 each notebook has a "secure cloud computer" that writes and runs code against sources, aimed at data analysis, Ultra first, then Pro | No | No | Free tier (about 50 sources per notebook); paid through Google AI plans; third-party listings disagree ($4.99 to $99.99/mo) **(?)** | No official API or MCP found; several unofficial MCP servers that drive a browser session or use cookies |
| **Knowt** | Turns notes, PDFs, slides and lecture recordings into notes, flashcards and practice tests; AI tutor "Kai" | Yes (PDF, PowerPoint, video, recordings) | No evidence of citations **(?)** | No (AP/SAT/ACT prep banks only) | No | No | No | Free (ads, AI limits); Ultra $7.99/mo billed yearly ($95.99) or $24.99 monthly | No |
| **MarginNote 5** (free update from MN4) | PDF/EPUB reader with excerpts, mind maps and flashcards; AI summary, Q&A, card generation, "Book Breakdown" | Yes (PDF, EPUB) | Excerpts link back to the page; AI answer citations **(?)** | No | No | Yes: annotation on the PDF; handwriting support not stated on the pricing page **(?)** | No | Pro lifetime $12.99 (iOS); Max $16.99/yr or $51.99 lifetime; Mac DMG $35 + $10; AI credit packs from $1.39 | "Custom AI": own provider and API key in Settings (per App Store listing). An "MN CLI" for AI agents is mentioned on the forum but looked unreleased **(?)** |
| **RemNote** | Notes + spaced repetition; PDF annotation; "Learn PDF" makes cards, quizzes and summaries; AI tutor chat, AI grading, exam scheduler | Yes (PDF, PPT for AI cards) | Cards link back to PDF highlights; AI answer citations **(?)** | No | No | Yes: PDF highlights, handwritten documents (1 on free) | Partial: "AI grading" of answers to its own questions, not review of free-form notes **(?)** | Free; Pro $8/mo yearly ($96); Pro with AI $18/mo yearly ($216) | No official MCP; a community MCP server exists |
| **Quizlet** (AI features) | Flashcards; "Magic Notes" turns notes, PDFs and slides into flashcards, outlines and practice tests; Learn and Test modes | Yes | No | No | No | No | No | Plus about $7.99/mo or $35.99 to $44.99/yr depending on region **(?)** | No |
| **Notion AI** | AI writing, Q&A and agents inside a workspace; can read attached PDFs | Partial (PDF attachments) | Yes, links to workspace pages it used; PDF citation detail unclear **(?)** | No | No | No | Partial: can be asked to review a page, but it edits freely | Full AI now in Business ($20/user/mo yearly, $24 monthly); limited trial on Free and Plus; Custom Agents billed in credits | Connects to other tools through MCP; Notion also runs its own MCP server **(?)** |
| **Goodnotes** | Handwritten notes and PDF annotation on iPad/Mac/web; "Goodnotes AI" answers questions, summarises, builds study sets | Yes (PDF import and markup) | Yes, cites source pages | No | No (a "Math Assist" was announced in 2024; current status unclear **(?)**) | Yes, the strongest ink in this list | Partial: real-time spellcheck on handwriting; AI can explain notes. "Create Mode" can also insert and edit content | Free (limited); Essential $11.99/yr; Pro $35.99/yr; AI Pass add-on $9.99/mo | No |
| **LiquidText** | PDF reader with excerpts, "ink links" across documents, a side workspace; AI credits | Yes (PDF, PPT converted to PDF) | Excerpts link to source | No | No | Yes, ink on paid tiers only | No | Free Basic (no ink); Live from about $3.99/user/mo; AI credit packs **(?)** | No |
| **StudyFetch** | Upload course material; AI tutor "Spark.E", flashcards, quizzes, live lecture assistant | Yes (PDF, slides, recordings, photos of notes) | Unclear **(?)** | No | No | No | No | Free (2 uploads); paid about $7.99 to $11.99/mo **(?)** | No |
| **General assistants** (ChatGPT Study Mode, Claude Learning mode, Gemini) | Tutoring style chat; can take uploaded slides and past exams in projects | Yes | Partial; varies by product | Ad hoc only: students paste past papers and ask for patterns | Partial: code tools exist but are not applied by default | No | Ad hoc, and they rewrite notes | Free tiers; paid about $20/mo | They are the MCP clients Marginalia would plug into |
| **Exam predictors** (e.g. AI Exam Analyzer, Brigo; small and new) | Upload past papers, get repeated questions, topic weightage and "likely topics" | Past papers only | No | Yes, the core feature | No | No | No | Mostly free or freemium **(?)** | No |

## Gaps Marginalia fills

1. **Nobody combines slides and past papers.** Study apps ingest slides; exam predictors ingest past papers. None found maps past-paper questions back to the slides that teach them, then ranks slides by exam weight.
2. **No coverage proof.** Every tool summarises; none proves every slide was used. A "100% of slides cited" check is unclaimed.
3. **Verified maths is still rare.** Gemini Notebook added code execution in July 2026, but it targets data analysis on paid plans and is not pitched as checking exam answers or flagging slide errors. No study app re-computes worked answers. This is the differentiator most at risk; move fast and measure it.
4. **AI that checks but never edits.** Goodnotes and Notion AI can rewrite or insert content. No tool found offers read-only feedback on the student's own margin notes against the cited slide.
5. **Slide-anchored margin pads.** Ink apps (Goodnotes, MarginNote, LiquidText) annotate on the page. None gives a fixed typed+ink pad beside each slide that the AI can read per slide.
6. **Bring your own AI with deterministic checks.** No study app found ships an official MCP server. The unofficial NotebookLM MCP servers show demand, but they are fragile browser hacks.
7. **Measured claims.** No competitor publishes accuracy numbers (citation precision, mapping F1, verifier ablation). One informal test of Gemini on five years of papers reported 70 to 80% accuracy on recurring themes but not exact questions, which is a useful baseline for the backtest idea.

## Things to borrow

- **Inline citations that jump to the source passage** (Gemini Notebook, Goodnotes). Make each citation open the slide with the passage highlighted.
- **Excerpts that link back to the page** (MarginNote, LiquidText). Notes generated from slides should keep a live link, not a copied string.
- **Lifetime licence plus AI credits, or bring-your-own key** (MarginNote). Fits the BYOK idea; students like no subscription.
- **Exam scheduler and spaced repetition built in** (RemNote). Confirms FSRS plus an exam date is expected, not a bonus.
- **Handwriting spellcheck as a light first step** (Goodnotes). A cheap version of the note checker to ship early.
- **Audio overviews and podcasts** (Gemini Notebook, Knowt). Matches the voice-notes "revision playlist" idea; low priority.
- **Generous free tier with clear limits** (Knowt, RemNote). Publish limits plainly; vague credit systems draw complaints.
- **Topic weightage and repeat-question views** (exam predictors). Copy the simple chart, then add what they lack: links to slides and a backtest.

## Notes

- **Name clash:** "Marginalia" is already the name of a well-known independent search engine (marginalia-search.com), and an MCP directory has a "marginalia" tag. Check before buying a domain or publishing an MCP server under that name.
- Re-check Quizlet's Q-Chat status. Some 2026 reviews call it live; one source says it was discontinued in June 2025.

## Sources

- Google, "NotebookLM is now Gemini Notebook" (16 July 2026): https://blog.google/innovation-and-ai/products/gemini-notebook/notebooklm-gemini-notebook/
- NotebookLM pricing (third-party, conflicting): https://toolradar.com/tools/notebooklm/pricing, https://glasp.ai/articles/notebooklm-2026, https://elephas.app/blog/what-is-notebooklm.md
- Unofficial NotebookLM MCP servers: https://mcp.directory/blog/notebooklm-mcp-complete-guide-2026, https://pypi.org/project/notebooklm-mcp-server/, https://mcpservers.org/servers/useapi-net-docs-api-gemini-notebook-v1-mcp
- Knowt plans: https://knowt.com/plans; features: https://knowt.com/ai
- MarginNote pricing: https://www.marginnote.com/en/pricing/; App Store: https://apps.apple.com/us/app/marginnote-4-ai-notes-mindmap/id1531657269; MCP/CLI forum thread: https://forum.marginnote.com/t/marginnote-mcp-server-for-interacting-programmatically-with-the-database/11495
- RemNote pricing: https://www.remnote.com/pricing; community MCP server: https://glama.ai/mcp/servers/@robert7/remnote-mcp-server
- Quizlet (third-party): https://aitoolsatlas.ai/tools/quizlet-ai/pricing, https://www.myengineeringbuddy.com/blog/quizlet-reviews-alternatives-pricing-offerings/, https://www.techlearning.com/how-to/what-is-quizlet-and-how-can-i-teach-with-it
- Notion AI pricing (third-party): https://www.breeze.pm/articles/notion-ai-pricing, https://www.sentra.app/articles/notion-ai-pricing
- Goodnotes: https://www.goodnotes.com/for-ai-assistants, https://www.goodnotes.com/blog/best-ai-notetaking-apps-handwritten-notes-pdfs
- LiquidText (third-party): https://www.capterra.com/p/264823/Liquid-Text/pricing, https://apps.apple.com/us/app/liquidtext-pdf-document-reader-annotate-excerpt/id922765270
- StudyFetch (third-party): https://tldv.io/blog/studyfetch-review/, https://www.zemith.com/de/contents/studyfetch-alternative-claude-gemini
- ChatGPT Study Mode / Claude Learning mode: https://techcrunch.com/2025/07/29/openai-launches-study-mode-in-chatgpt, https://www.tomsguide.com/ai/i-tested-chatgpt-5-study-mode-vs-claude-learning-mode-with-7-prompts-heres-the-winner
- Exam predictors: https://www.producthunt.com/products/ai-exam-analyzer, https://brigo-app.vercel.app/blog/ai-exam-prediction-for-students-how-it-works-5-best-tools-2026, https://perplexityaimagazine.com/ai-news/students-using-google-gemini-predict-exam-questions/
