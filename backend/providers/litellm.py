"""Native tool-choice compatibility for the explicitly supported Sonnet model."""

from langchain_openai import ChatOpenAI


class AutomaticToolChoiceChatOpenAI(ChatOpenAI):
    """Keep ToolStrategy declarations while avoiding unsupported forced selection."""

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        if tool_choice in ("any", "required"):
            tool_choice = "auto"
        return super().bind_tools(tools, tool_choice=tool_choice, **kwargs)
