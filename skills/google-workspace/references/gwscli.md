# gwscli commands for each task

This is the gwscli command for each task the skill teaches for gws. Every command runs through the gws-accounts wrapper, so each names an account, and a write names the tier whose credential grants it. The tier names below are the usual ones (`read`, `modify`, `send`, `write`); the wrapper's `no account selected` error lists each account's own tiers with what they grant. The flags are those of gwscli 1.0.24.

- Write each flag as `--flag=value`. Before the tool, the wrapper refuses a space-separated one, a short one such as `-o`, and an empty argument.
- An array flag (`stringArray` in `--help`) takes one item per use: repeat it, as in `--to=a@example.com --to=b@example.com`.
- A flag that `--help` marks "(JSON formatted string)" takes one JSON object.
- `GWS_ACCOUNT=<account> gwscli <service> --help` lists a service's tools, `gwscli <service> <tool> --help` a tool's flags, and `--help --show-scopes` the scopes a tool accepts. The wrapper counts each of these like a call of the tool.

## Gmail

```bash
# Search: counts 10. --pageSize 1-50 (default 20); --pageToken for the next page.
GWS_ACCOUNT=<account> gwscli gmail search_threads --query='from:a@example.com newer_than:7d'
# Read a thread, or one message (--messageFormat=FULL_CONTENT for the HTML body).
GWS_ACCOUNT=<account> gwscli gmail get_thread --threadId=<thread id>
GWS_ACCOUNT=<account> gwscli gmail get_message --messageId=<message id>
```

`search_threads` returns at most five messages of each thread, without bodies; read a thread with `get_thread`.

### Send, reply, forward

```bash
GWS_ACCOUNT=<account> GWS_TIER=send gwscli gmail send_message --to=a@example.com --subject=Hi --body=Hello
GWS_ACCOUNT=<account> GWS_TIER=send gwscli gmail reply --messageId=<message id> --body='Thanks, done.'     # --replyAll for every recipient
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail forward --messageId=<message id> --to=b@example.com --forwardText='See below.'
```

- `--body` is plain text: do not write Markdown in it. `--htmlBody` carries formatted text.
- Repeat `--to`, `--cc` and `--bcc` once per recipient.
- `reply` accepts a `gmail.send` credential, unlike gws's `+reply`. `forward` needs `gmail.modify` or `https://mail.google.com/`.
- On a credential that can only send, `send_message --replyThreadId=<thread id>` sends a new message in an existing thread. `--replyToMessageId` needs a credential that can read mail.
- `send_message`, `reply`, `forward` and `create_draft` take `--attachments`, at most 25 MB in total. For a larger file, upload it to Drive and put its link in the body.

### Drafts

```bash
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail create_draft --to=a@example.com --subject=Hi --body=Hello    # --replyToMessageId=<message id> for a reply
GWS_ACCOUNT=<account> gwscli gmail list_drafts                                                                 # counts 10
GWS_ACCOUNT=<account> gwscli gmail get_draft --draftId=<draft id>
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail update_draft --draftId=<draft id> --body='New text'
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail send_message --draftId=<draft id>
```

`update_draft` keeps a field you leave out, with two exceptions: giving only one of `--body` and `--htmlBody` clears the other, and attachments you do not send again are removed.

### Labels, archive, trash

```bash
GWS_ACCOUNT=<account> gwscli gmail list_labels                                                                 # label IDs and names
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail label_thread --threadId=<thread id> --labelIds=<label id>
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail unlabel_thread --threadId=<thread id> --labelIds=INBOX       # archive
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail update_message_labels --messageId=<message id> --removeLabelIds=UNREAD    # mark read
GWS_ACCOUNT=<account> GWS_TIER=modify gwscli gmail trash_thread --threadId=<thread id>                         # trash_message --messageId=… for one message
```

`untrash_thread` and `untrash_message` take a thread or message out of the Trash, but not back into the Inbox: add the `INBOX` label for that.

### No MCP tool

- **Attachment download.** `get_message` returns an attachment's metadata, such as its name, not its content.
- **History and watch.**

An agent cannot do these through gwscli. For an account held to gwscli, or for any account from 2027-02-01, tell the user; do not fall back to gws or a REST call.

## Drive

```bash
GWS_ACCOUNT=<account> gwscli drive list_recent_files --pageSize=10
GWS_ACCOUNT=<account> gwscli drive search_files --query="title contains 'Q3'"
GWS_ACCOUNT=<account> gwscli drive search_files --query="parentId = '<folder id>'"                 # a folder's direct children
GWS_ACCOUNT=<account> gwscli drive get_file_metadata --fileId=<file id>
GWS_ACCOUNT=<account> gwscli drive read_file_content --fileId=<file id>                            # the file as text
GWS_ACCOUNT=<account> gwscli drive download_file_content --fileId=<file id> --destinationPath=./report.pdf --exportMimeType=application/pdf
GWS_ACCOUNT=<account> GWS_TIER=write gwscli drive create_file --filePath=./report.pdf --title=report.pdf --contentMimeType=application/pdf --parentId=<folder id>
GWS_ACCOUNT=<account> GWS_TIER=write gwscli drive share_file --fileId=<file id> --emailAddress=a@example.com --role=reader
GWS_ACCOUNT=<account> GWS_TIER=write gwscli drive update_file --fileId=<file id> --parentId=<folder id>      # move
GWS_ACCOUNT=<account> GWS_TIER=write gwscli drive copy_file --fileId=<file id> --title='Q3 plan (copy)'
GWS_ACCOUNT=<account> GWS_TIER=write gwscli drive trash_file --fileId=<file id>
```

- **Search.** `--query` takes Drive's own terms: `title contains`, `fullText contains`, `mimeType =`, `modifiedTime >`, `parentId =`, `'<folder id>' in ancestors`, `owner = 'me'`, `sharedWithMe = true`, `trashed = true`. Combine them with `and`, `or`, `not` and parentheses, and single-quote strings. Keep file-type words ("deck", "spreadsheet", "pdf") out of `title` clauses and use `mimeType` for them. `--orderBy='modifiedTime desc'` sorts.
- **Read.** `read_file_content` returns text for Docs, Sheets, Slides, PDFs, Office files, images and text files; `--includeComments` adds the comments of a Doc, Sheet or Slides deck.
- **Download.** `--exportMimeType` applies to native Docs, Sheets and Slides and is ignored for other files, so the same call fetches the bytes of an uploaded Office file or PDF. `--destinationPath` (`-o`) takes a file or a directory; without it, gwscli saves the file under `drive_downloads/<file id>/` in the working directory ([Google's guide](https://developers.google.com/workspace/guides/workspace-cli)).
- **Upload.** `create_file` turns content into a native Google file when Google has an equivalent type, unless `--disableConversionToGoogleType` is set. `--textContent` uploads text given on the command line instead of a file.
- **Share.** The roles are `organizer` and `fileOrganizer` (shared drives), `writer`, `commenter` and `reader`. Name exactly one of `--emailAddress`, `--chatSpaceId` or `--permissionId`.
- **Move.** `update_file --parentId` replaces the file's parent. Find the destination folder's ID with `search_files`.

## Docs

```bash
GWS_ACCOUNT=<account> gwscli docs read_doc --documentId=<document id>            # documents.get JSON: text, structure, indexes
GWS_ACCOUNT=<account> GWS_TIER=write gwscli docs update_doc --documentId=<document id> \
  --requests='{"insertText":{"location":{"index":1},"text":"Summary\n"}}' \
  --requests='{"createParagraphBullets":{"range":{"startIndex":1,"endIndex":9},"bulletPreset":"BULLET_DISC_CIRCLE_SQUARE"}}'
```

Each `--requests` is one `documents.batchUpdate` request object, as JSON; `update_doc` applies them in order, and applies none if one is invalid. `drive read_file_content` returns the text without the structure, which is enough for reading.

Its `--help` lists every request type and adds:

- The body starts at index 1; index 0 is a section break.
- When one call inserts or deletes at several places, order the requests from the highest index to the lowest, or earlier ones shift the indexes of later ones.
- A line break in inserted text is the JSON escape `\n`, never `\\n`, which inserts the two characters.

The skill's formatting rules apply:

- **Native structure.** Make bullet lists with `createParagraphBullets`, never with literal `•` or `◦` in the text.
- **Hyperlinked display text.** Insert the words, then link them: `{"updateTextStyle":{"range":{"startIndex":<start>,"endIndex":<end>},"textStyle":{"link":{"url":"https://…"}},"fields":"link"}}`.
- **Match adjacent content.** Read the neighbors' style in `read_doc` first and copy it. Table cells use `NORMAL_TEXT`, never a heading.
- **Never overwrite concurrent human edits.** Re-read right before writing, and pass `--writeControl='{"requiredRevisionId":"<revisionId from read_doc>"}'`: the update then fails if the document changed since that read.

**Tabs** are batchUpdate requests too: `addDocumentTab`, whose `tabProperties` carry `title`, `iconEmoji`, `parentTabId` and `index`; `deleteTab` with a `tabId`; and `updateDocumentTabProperties`, with `tabProperties` (including the `tabId`) and `fields`. A request targets a tab with `tabId` in its `location` or `range`, or `replaceAllText` with `tabsCriteria.tabIds`. `read_doc` has no flag for tab content in gwscli 1.0.24; `gwscli docs read_doc --schema` shows whether its output carries tabs.

## Sheets

```bash
GWS_ACCOUNT=<account> gwscli sheets get_values --spreadsheetId=<spreadsheet id> --range='Sheet1!A1:C10'
GWS_ACCOUNT=<account> gwscli sheets get_spreadsheet --spreadsheetId=<spreadsheet id>              # sheets and properties; --includeGridData adds cells
GWS_ACCOUNT=<account> GWS_TIER=write gwscli sheets update_values --spreadsheetId=<spreadsheet id> --range='Sheet1!A1:B2' --values='["Name","Total"]' --values='["Ada",3]'
GWS_ACCOUNT=<account> GWS_TIER=write gwscli sheets append_values --spreadsheetId=<spreadsheet id> --range='Sheet1!A1' --values='["Grace",5]'
```

- Single-quote ranges: bash reads `!` as history expansion.
- `--values` takes one row per use, as a JSON array of strings, numbers and booleans; `""` empties a cell. `--help` describes the whole as an array of arrays, one inner array per row: if gwscli refuses the one-row-per-use form, read `gwscli sheets update_values --help` again.
- `update_formulas` writes formulas. `update_spreadsheet --requests='<spreadsheets.batchUpdate request JSON>'` changes formatting and structure; match the formatting of neighboring cells.

## Slides

```bash
GWS_ACCOUNT=<account> gwscli slides read_presentation --presentationId=<presentation id>
GWS_ACCOUNT=<account> gwscli slides read_slide_page --presentationId=<presentation id> --pageId=<page id>
GWS_ACCOUNT=<account> GWS_TIER=write gwscli slides update_presentation --presentationId=<presentation id> \
  --requests='{"replaceAllText":{"containsText":{"text":"{{client}}","matchCase":true},"replaceText":"Example Corp"}}'
```

Each `--requests` is one `presentations.batchUpdate` request object; `--help` lists the types.

## Calendar

```bash
GWS_ACCOUNT=<account> gwscli calendar list_calendars
GWS_ACCOUNT=<account> gwscli calendar list_events --calendarId=primary --startTime=2027-02-01T09:00:00 --endTime=2027-02-05T18:00:00
GWS_ACCOUNT=<account> gwscli calendar search_events --query='quarterly review'
GWS_ACCOUNT=<account> gwscli calendar get_event --eventId=<event id>
```

- `--startTime` and `--endTime` are local times with no UTC offset and no `Z`, unless the user gave an offset. When the user names a time zone, pass `--timeZone=<IANA name>`. Without them, `list_events` covers now to seven days ahead.
- `search_events` searches the primary calendar only.

## Tasks

```bash
GWS_ACCOUNT=<account> gwscli tasks list_task_lists
GWS_ACCOUNT=<account> gwscli tasks list_tasks --filter='{"taskListId":"~default"}'
```

- Without `taskListId`, `list_tasks` returns the tasks of every list. `state` in `--filter` defaults to `UNCOMPLETED`.
- `create_task`, `complete_task`, `update_task` and the other writes go on the write tier; `gwscli tasks --help` lists them.

## Admin SDK

Google gives no MCP tool for the Admin SDK (Directory and the rest). An agent cannot use it through gwscli: for an account held to gwscli, or for any account from 2027-02-01, tell the user.

## Gotchas

- **A name you guessed that is not there proves nothing.** gwscli's tools carry Google's names (`search_threads`, `unlabel_thread`, `addDocumentTab`). `gwscli <service> --help` lists every tool, and `gwscli <service> <tool> --help` every flag. Enumerate, then conclude.
- **`{}` is an empty result.** Gmail's search and list tools answer `{}` when nothing matches; that is not an error.
- **A write can need a person's approval.** Standard input is closed, so such a call fails instead of waiting. Tell the user what it would have done.
- **Unverified OAuth apps are limited to about 25 scopes.** Give a tier the scopes its tools need, not all of them.
