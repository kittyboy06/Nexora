using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Nexora.Desktop.Models;
using Nexora.Desktop.Services;
using Xunit;

namespace Nexora.Desktop.Tests;

public class CoreUtilitiesTests
{
    [Fact]
    public void ThinkingBlockParser_ParsesMultipleAndStreamingBlocks()
    {
        var completed = ThinkingBlockParser.Parse("<think>Step A</think>\nMiddle\n<think>Step B");
        Assert.Equal("Step A\n\nStep B", completed.Thinking);
        Assert.Equal("Middle", completed.Answer);
        Assert.True(completed.IsThinkingActive);
    }

    [Fact]
    public void MarkdownBlockParser_ParsesHeadingsCodeTablesListsAndRuns()
    {
        var md = """
# Heading One

Paragraph with **bold** and `inline`.

```python
print(1)
```

---

| Col A | `Col B` |
| --- | --- |
| v1 | **v2** |

- Item 1
2. Item 2
""";

        var blocks = MarkdownBlockParser.ParseBlocks(md);
        Assert.Equal(7, blocks.Count);
        var heading = Assert.IsType<MarkdownHeadingBlock>(blocks[0]);
        Assert.Equal(1, heading.Level);
        Assert.Equal("Heading One", heading.Text);

        var para = Assert.IsType<MarkdownParagraphBlock>(blocks[1]);
        Assert.Contains(para.Inlines, r => r.IsBold && r.Text == "bold");
        Assert.Contains(para.Inlines, r => r.IsCode && r.Text == "inline");

        var code = Assert.IsType<MarkdownCodeBlock>(blocks[2]);
        Assert.Equal("python", code.Language);
        Assert.Equal("print(1)", code.Code);

        Assert.IsType<MarkdownHorizontalRuleBlock>(blocks[3]);

        var table = Assert.IsType<MarkdownTableBlock>(blocks[4]);
        Assert.Equal(2, table.Rows.Count);
        Assert.Equal("Col B", table.Rows[0][1]);
        Assert.Equal("v2", table.Rows[1][1]);

        var bullet = Assert.IsType<MarkdownListItemBlock>(blocks[5]);
        Assert.Equal("•", bullet.Marker);
        var numbered = Assert.IsType<MarkdownListItemBlock>(blocks[6]);
        Assert.Equal("2.", numbered.Marker);
    }

    [Fact]
    public void ObservableCollectionExtensions_ReplaceAll_ReplacesSafely()
    {
        var col = new ObservableCollection<string> { "a", "b" };
        col.ReplaceAll(col.Where(s => s == "b"));
        Assert.Single(col);
        Assert.Equal("b", col[0]);
    }

    [Fact]
    public async Task AsyncPollingController_PollsUntilStoppedAndDisposesCleanly()
    {
        using var poller = new AsyncPollingController();
        var count = 0;
        var done = new TaskCompletionSource<bool>();

        poller.StartIfNotRunning(
            _ =>
            {
                if (Interlocked.Increment(ref count) >= 2)
                {
                    done.TrySetResult(true);
                    return Task.FromResult(false);
                }
                return Task.FromResult(true);
            },
            TimeSpan.FromMilliseconds(10));

        await done.Task.WaitAsync(TimeSpan.FromSeconds(2));
        Assert.Equal(2, count);
    }

    [Fact]
    public void McpServerConfigDto_EndpointDisplay_HandlesStdioAndRemote()
    {
        var stdio = new McpServerConfigDto
        {
            Transport = "stdio",
            Command = "npx",
            Args = new List<string> { "-y", "@modelcontextprotocol/server-filesystem" }
        };
        Assert.False(stdio.IsRemote);
        Assert.Equal("npx -y @modelcontextprotocol/server-filesystem", stdio.EndpointDisplay);

        var remote = new McpServerConfigDto
        {
            Transport = "http",
            Url = "https://mcp.example.com/rpc"
        };
        Assert.True(remote.IsRemote);
        Assert.Equal("https://mcp.example.com/rpc", remote.EndpointDisplay);
    }
}
