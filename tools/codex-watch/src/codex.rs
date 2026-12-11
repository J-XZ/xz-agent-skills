use crate::json::{self, JsonValue};

const MAX_CMD_OUTPUT_LINES: usize = 20;
const MAX_CMD_OUTPUT_CHARS: usize = 1600;
const MAX_INLINE_ARGS_CHARS: usize = 200;

pub struct Formatter {
    color: bool,
    turn_count: usize,
}

impl Formatter {
    pub fn new(color: bool) -> Self {
        Self {
            color,
            turn_count: 0,
        }
    }

    pub fn format_line(&mut self, raw_line: &str) -> Option<String> {
        let trimmed = raw_line.trim();
        if trimmed.is_empty() {
            return None;
        }
        let val = match json::parse(trimmed) {
            Ok(v) => v,
            Err(_) => {
                return Some(format!("{} {}", self.paint("2", "[RAW]"), trimmed));
            }
        };
        let event_type = match val.get("type").and_then(|v| v.as_str()) {
            Some(t) => t,
            None => {
                return Some(format!(
                    "{} {}",
                    self.paint("2", "[JSON]"),
                    truncate_chars(&val.to_compact_string(), 300)
                ));
            }
        };

        match event_type {
            "thread.started" => {
                let tid = val
                    .get("thread_id")
                    .or_else(|| val.get("session_id"))
                    .and_then(|v| v.as_str())
                    .unwrap_or("unknown");
                Some(format!(
                    "{} {}",
                    self.paint("1;36", "[SESSION]"),
                    self.paint("36", tid)
                ))
            }
            "turn.started" => {
                self.turn_count += 1;
                Some(self.paint("1;34", &format!("── Turn #{} ──", self.turn_count)))
            }
            "turn.completed" => Some(self.format_turn_completed(&val)),
            "turn.failed" => {
                let msg = extract_error_message(val.get("error").or_else(|| val.get("message")));
                Some(format!(
                    "{} {}",
                    self.paint("1;31", "[TURN FAILED]"),
                    msg
                ))
            }
            "error" => {
                let msg = extract_error_message(val.get("message").or_else(|| val.get("error")));
                if msg.starts_with("Reconnecting") {
                    Some(format!("{} {}", self.paint("33", "[RECONNECT]"), msg))
                } else {
                    Some(format!("{} {}", self.paint("1;31", "[ERROR]"), msg))
                }
            }
            "item.started" => val
                .get("item")
                .and_then(|item| self.format_item("started", item)),
            "item.updated" => val
                .get("item")
                .and_then(|item| self.format_item("updated", item)),
            "item.completed" => val
                .get("item")
                .and_then(|item| self.format_item("completed", item)),
            other => Some(format!(
                "{} {}",
                self.paint("2", &format!("[EVENT:{other}]")),
                truncate_chars(&val.to_compact_string(), 240)
            )),
        }
    }

    fn format_turn_completed(&self, val: &JsonValue) -> String {
        let mut parts = Vec::new();
        if let Some(usage) = val.get("usage") {
            if let Some(n) = usage.get("input_tokens").and_then(|v| v.as_i64()) {
                parts.push(format!("in={n}"));
            }
            if let Some(n) = usage.get("cached_input_tokens").and_then(|v| v.as_i64()) {
                if n > 0 {
                    parts.push(format!("cached={n}"));
                }
            }
            if let Some(n) = usage.get("output_tokens").and_then(|v| v.as_i64()) {
                parts.push(format!("out={n}"));
            }
            if let Some(n) = usage.get("reasoning_output_tokens").and_then(|v| v.as_i64()) {
                if n > 0 {
                    parts.push(format!("reasoning={n}"));
                }
            }
        }
        if parts.is_empty() {
            self.paint("1;32", "[TURN DONE]")
        } else {
            format!(
                "{} {}",
                self.paint("1;32", "[TURN DONE]"),
                self.paint("2", &format!("tokens({})", parts.join(", ")))
            )
        }
    }

    fn format_item(&self, phase: &str, item: &JsonValue) -> Option<String> {
        let item_type = item
            .get("type")
            .and_then(|v| v.as_str())
            .unwrap_or("unknown");

        match item_type {
            "agent_message" => {
                if phase == "started" {
                    return None;
                }
                let text = item.get("text").and_then(|v| v.as_str()).unwrap_or("").trim();
                if text.is_empty() {
                    return None;
                }
                Some(format!(
                    "{}\n{}",
                    self.paint("1;32", "[ASSISTANT]"),
                    indent_block(text, "  ")
                ))
            }
            "reasoning" => {
                if phase == "started" {
                    return None;
                }
                let text = item.get("text").and_then(|v| v.as_str()).unwrap_or("").trim();
                if text.is_empty() {
                    return None;
                }
                if !text.contains('\n') {
                    Some(format!(
                        "{} {}",
                        self.paint("35", "[THINKING]"),
                        self.paint("2", text)
                    ))
                } else {
                    Some(format!(
                        "{}\n{}",
                        self.paint("35", "[THINKING]"),
                        self.paint("2", &indent_block(text, "  "))
                    ))
                }
            }
            "command_execution" => self.format_command_execution(phase, item),
            "file_change" => self.format_file_change(phase, item),
            "mcp_tool_call" => self.format_mcp_tool_call(phase, item),
            "collab_tool_call" => self.format_collab_tool_call(phase, item),
            "web_search" => {
                if phase == "started" {
                    return None;
                }
                let query = item
                    .get("query")
                    .and_then(|v| v.as_str())
                    .unwrap_or("");
                Some(format!("{} {}", self.paint("36", "[SEARCH]"), query))
            }
            "todo_list" => self.format_todo_list(phase, item),
            "error" => {
                let msg = extract_error_message(
                    item.get("message")
                        .or_else(|| item.get("error"))
                        .or_else(|| item.get("text")),
                );
                Some(format!("{} {}", self.paint("33", "[WARN]"), msg))
            }
            other => Some(format!(
                "{} {}",
                self.paint("2", &format!("[ITEM:{other}:{phase}]")),
                truncate_chars(&item.to_compact_string(), 240)
            )),
        }
    }

    fn format_command_execution(&self, phase: &str, item: &JsonValue) -> Option<String> {
        let cmd = item
            .get("command")
            .and_then(|v| v.as_str())
            .unwrap_or("<command>");
        if phase == "started" {
            return Some(format!(
                "{} {}",
                self.paint("1;33", "[CMD ▶]"),
                self.paint("33", cmd)
            ));
        }
        if phase == "updated" {
            return None;
        }
        let status = item
            .get("status")
            .and_then(|v| v.as_str())
            .unwrap_or("completed");
        let exit_code = item.get("exit_code").and_then(|v| v.as_i64());
        let ok = status == "completed" && exit_code.unwrap_or(0) == 0;
        let badge = match (ok, exit_code) {
            (true, Some(c)) => self.paint("32", &format!("[CMD ✓ exit={c}]")),
            (true, None) => self.paint("32", "[CMD ✓]"),
            (false, Some(c)) => self.paint("1;31", &format!("[CMD ✗ {status} exit={c}]")),
            (false, None) => self.paint("1;31", &format!("[CMD ✗ {status}]")),
        };
        let output = item
            .get("aggregated_output")
            .or_else(|| item.get("output"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim();
        if output.is_empty() {
            Some(format!("{badge} {cmd}"))
        } else {
            let preview = format_output_preview(output, MAX_CMD_OUTPUT_LINES, MAX_CMD_OUTPUT_CHARS);
            Some(format!(
                "{badge} {cmd}\n{}",
                self.paint("2", &indent_block(&preview, "  | "))
            ))
        }
    }

    fn format_file_change(&self, phase: &str, item: &JsonValue) -> Option<String> {
        if phase == "started" {
            return None;
        }
        let status = item
            .get("status")
            .and_then(|v| v.as_str())
            .unwrap_or("completed");
        let badge = if status == "completed" {
            self.paint("1;36", "[FILES ✓]")
        } else {
            self.paint("1;31", &format!("[FILES ✗ {status}]"))
        };
        let mut lines = vec![badge];
        if let Some(changes) = item.get("changes").and_then(|v| v.as_array()) {
            for change in changes {
                let kind = change
                    .get("kind")
                    .and_then(|v| v.as_str())
                    .unwrap_or("update");
                let path = change.get("path").and_then(|v| v.as_str()).unwrap_or("?");
                let marker = match kind {
                    "add" => self.paint("32", "+"),
                    "delete" => self.paint("31", "-"),
                    _ => self.paint("33", "~"),
                };
                lines.push(format!("  {marker} {path}"));
            }
        }
        Some(lines.join("\n"))
    }

    fn format_mcp_tool_call(&self, phase: &str, item: &JsonValue) -> Option<String> {
        let server = item.get("server").and_then(|v| v.as_str()).unwrap_or("mcp");
        let tool = item.get("tool").and_then(|v| v.as_str()).unwrap_or("tool");
        if phase == "started" {
            let args = item
                .get("arguments")
                .filter(|v| !v.is_null())
                .map(|v| truncate_chars(&v.to_compact_string(), MAX_INLINE_ARGS_CHARS));
            return match args {
                Some(a) => Some(format!(
                    "{} {server}.{tool} {}",
                    self.paint("36", "[MCP ▶]"),
                    self.paint("2", &a)
                )),
                None => Some(format!("{} {server}.{tool}", self.paint("36", "[MCP ▶]"))),
            };
        }
        if phase == "updated" {
            return None;
        }
        let status = item
            .get("status")
            .and_then(|v| v.as_str())
            .unwrap_or("completed");
        if let Some(err) = item.get("error").filter(|v| !v.is_null()) {
            let msg = extract_error_message(Some(err));
            return Some(format!(
                "{} {server}.{tool}: {msg}",
                self.paint("1;31", &format!("[MCP ✗ {status}]"))
            ));
        }
        let summary = extract_mcp_result_text(item.get("result"));
        let badge = if status == "completed" {
            self.paint("32", "[MCP ✓]")
        } else {
            self.paint("1;31", &format!("[MCP ✗ {status}]"))
        };
        match summary {
            Some(text) if !text.is_empty() => Some(format!(
                "{badge} {server}.{tool}\n{}",
                self.paint(
                    "2",
                    &indent_block(&format_output_preview(&text, 6, 400), "  | ")
                )
            )),
            _ => Some(format!("{badge} {server}.{tool}")),
        }
    }

    fn format_collab_tool_call(&self, phase: &str, item: &JsonValue) -> Option<String> {
        let tool = item.get("tool").and_then(|v| v.as_str()).unwrap_or("collab");
        let status = item
            .get("status")
            .and_then(|v| v.as_str())
            .unwrap_or(phase);
        if phase == "started" {
            let prompt = item
                .get("prompt")
                .and_then(|v| v.as_str())
                .map(|p| truncate_chars(p.trim(), 160));
            return match prompt {
                Some(p) if !p.is_empty() => Some(format!(
                    "{} {tool} {}",
                    self.paint("36", "[COLLAB ▶]"),
                    self.paint("2", &p)
                )),
                _ => Some(format!("{} {tool}", self.paint("36", "[COLLAB ▶]"))),
            };
        }
        if phase == "updated" {
            return None;
        }
        let badge = if status == "completed" {
            self.paint("32", "[COLLAB ✓]")
        } else {
            self.paint("1;31", &format!("[COLLAB ✗ {status}]"))
        };
        let count = item
            .get("receiver_thread_ids")
            .and_then(|v| v.as_array())
            .map(|a| a.len())
            .unwrap_or(0);
        if count > 0 {
            Some(format!("{badge} {tool} (agents={count})"))
        } else {
            Some(format!("{badge} {tool}"))
        }
    }

    fn format_todo_list(&self, phase: &str, item: &JsonValue) -> Option<String> {
        let items = item.get("items").and_then(|v| v.as_array())?;
        let label = match phase {
            "started" => "[TODO]",
            "updated" => "[TODO UPDATE]",
            _ => "[TODO DONE]",
        };
        let mut lines = vec![self.paint("36", label)];
        for entry in items {
            let done = entry
                .get("completed")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            let text = entry.get("text").and_then(|v| v.as_str()).unwrap_or("");
            let box_mark = if done {
                self.paint("32", "[x]")
            } else {
                self.paint("2", "[ ]")
            };
            lines.push(format!("  {box_mark} {text}"));
        }
        Some(lines.join("\n"))
    }

    fn paint(&self, code: &str, text: &str) -> String {
        if self.color {
            format!("\x1b[{code}m{text}\x1b[0m")
        } else {
            text.to_string()
        }
    }
}

fn extract_error_message(val: Option<&JsonValue>) -> String {
    match val {
        None | Some(JsonValue::Null) => "unknown error".to_string(),
        Some(JsonValue::Str(s)) => s.clone(),
        Some(obj @ JsonValue::Object(_)) => obj
            .get("message")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string())
            .unwrap_or_else(|| obj.to_compact_string()),
        Some(other) => other.to_compact_string(),
    }
}

fn extract_mcp_result_text(result: Option<&JsonValue>) -> Option<String> {
    let obj = result?.as_object()?;
    let content = obj.get("content")?.as_array()?;
    let mut texts = Vec::new();
    for block in content {
        if block.get("type").and_then(|v| v.as_str()) == Some("text") {
            if let Some(t) = block.get("text").and_then(|v| v.as_str()) {
                let t = t.trim();
                if !t.is_empty() {
                    texts.push(t);
                }
            }
        }
    }
    if texts.is_empty() {
        None
    } else {
        Some(texts.join("\n"))
    }
}

fn indent_block(text: &str, prefix: &str) -> String {
    text.lines()
        .map(|line| format!("{prefix}{line}"))
        .collect::<Vec<_>>()
        .join("\n")
}

fn truncate_chars(text: &str, max_chars: usize) -> String {
    let mut iter = text.chars();
    let collected: String = iter.by_ref().take(max_chars).collect();
    if iter.next().is_some() {
        format!("{collected}…")
    } else {
        collected
    }
}

fn format_output_preview(output: &str, max_lines: usize, max_chars: usize) -> String {
    let all_lines: Vec<&str> = output.lines().collect();
    let omitted = all_lines.len().saturating_sub(max_lines);
    let mut joined = all_lines
        .into_iter()
        .take(max_lines)
        .collect::<Vec<_>>()
        .join("\n");
    let was_char_truncated = joined.chars().count() > max_chars;
    if was_char_truncated {
        joined = truncate_chars(&joined, max_chars);
    }
    if omitted > 0 {
        joined.push_str(&format!("\n... ({omitted} more lines)"));
    }
    joined
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_core_codex_lifecycle_events() {
        let mut fmt = Formatter::new(false);

        let s = fmt
            .format_line(r#"{"type":"thread.started","thread_id":"thr-123"}"#)
            .unwrap();
        assert_eq!(s, "[SESSION] thr-123");

        let t = fmt.format_line(r#"{"type":"turn.started"}"#).unwrap();
        assert_eq!(t, "── Turn #1 ──");

        let r = fmt
            .format_line(
                r#"{"type":"item.completed","item":{"id":"i0","type":"reasoning","text":"**Checking files**"}}"#,
            )
            .unwrap();
        assert_eq!(r, "[THINKING] **Checking files**");

        let c_start = fmt
            .format_line(
                r#"{"type":"item.started","item":{"id":"i1","type":"command_execution","command":"bash -lc ls","aggregated_output":"","exit_code":null,"status":"in_progress"}}"#,
            )
            .unwrap();
        assert_eq!(c_start, "[CMD ▶] bash -lc ls");

        let c_done = fmt
            .format_line(
                r#"{"type":"item.completed","item":{"id":"i1","type":"command_execution","command":"bash -lc ls","aggregated_output":"a.rs\nb.rs\n","exit_code":0,"status":"completed"}}"#,
            )
            .unwrap();
        assert!(c_done.contains("[CMD ✓ exit=0] bash -lc ls"));
        assert!(c_done.contains("  | a.rs"));

        let f = fmt
            .format_line(
                r#"{"type":"item.completed","item":{"id":"i2","type":"file_change","changes":[{"path":"src/main.rs","kind":"update"},{"path":"new.rs","kind":"add"}],"status":"completed"}}"#,
            )
            .unwrap();
        assert!(f.contains("[FILES ✓]"));
        assert!(f.contains("  ~ src/main.rs"));
        assert!(f.contains("  + new.rs"));

        let a = fmt
            .format_line(
                r#"{"type":"item.completed","item":{"id":"i3","type":"agent_message","text":"All done.\nSTATUS: DONE"}}"#,
            )
            .unwrap();
        assert!(a.contains("[ASSISTANT]"));
        assert!(a.contains("  STATUS: DONE"));

        let done = fmt
            .format_line(
                r#"{"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":80,"output_tokens":20,"reasoning_output_tokens":5}}"#,
            )
            .unwrap();
        assert_eq!(
            done,
            "[TURN DONE] tokens(in=100, cached=80, out=20, reasoning=5)"
        );
    }

    #[test]
    fn formats_mcp_todo_errors_and_non_json() {
        let mut fmt = Formatter::new(false);

        let m = fmt
            .format_line(
                r#"{"type":"item.completed","item":{"id":"i5","type":"mcp_tool_call","server":"docs","tool":"search","arguments":{"q":"x"},"result":{"content":[{"type":"text","text":"Found 3"}]},"error":null,"status":"completed"}}"#,
            )
            .unwrap();
        assert!(m.contains("[MCP ✓] docs.search"));
        assert!(m.contains("Found 3"));

        let todo = fmt
            .format_line(
                r#"{"type":"item.updated","item":{"id":"i8","type":"todo_list","items":[{"text":"Read","completed":true},{"text":"Write","completed":false}]}}"#,
            )
            .unwrap();
        assert!(todo.contains("[TODO UPDATE]"));
        assert!(todo.contains("  [x] Read"));
        assert!(todo.contains("  [ ] Write"));

        let re = fmt
            .format_line(r#"{"type":"error","message":"Reconnecting... 1/5"}"#)
            .unwrap();
        assert_eq!(re, "[RECONNECT] Reconnecting... 1/5");

        let fail = fmt
            .format_line(r#"{"type":"turn.failed","error":{"message":"boom"}}"#)
            .unwrap();
        assert_eq!(fail, "[TURN FAILED] boom");

        let raw = fmt.format_line("plain fallback line").unwrap();
        assert_eq!(raw, "[RAW] plain fallback line");
    }
}
