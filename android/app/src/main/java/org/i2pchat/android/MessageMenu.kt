package org.i2pchat.android

/** Actions shown in the long-press menu, in display order. */
enum class MessageMenuAction {
    Reply,
    Open,
    SaveFile,
    SaveMemory,
    SaveSealed,
    OpenFolder,
    CopyFilename,
    CopyText,
    Retry,
    Delete,
}

data class MessageMenuContext(
    val hasPath: Boolean = false,
    val hasMemory: Boolean = false,
    val hasSealed: Boolean = false,
    val hasFolder: Boolean = false,
    val hasCaptionOnly: Boolean = false,
    val hasText: Boolean = false,
    val hasFile: Boolean = false,
    val canReply: Boolean = false,
    val canRetry: Boolean = false,
    val canDelete: Boolean = false,
    val canSaveFile: Boolean = false,
    val canSaveMemory: Boolean = false,
    val canSaveSealed: Boolean = false,
)

fun messageMenuActions(ctx: MessageMenuContext): List<MessageMenuAction> {
    val actions = ArrayList<MessageMenuAction>()
    if (ctx.canReply) actions += MessageMenuAction.Reply
    if (ctx.hasPath) {
        actions += MessageMenuAction.Open
        if (ctx.canSaveFile) actions += MessageMenuAction.SaveFile
    }
    if (ctx.hasMemory && ctx.canSaveMemory) actions += MessageMenuAction.SaveMemory
    if (ctx.hasSealed && ctx.canSaveSealed) actions += MessageMenuAction.SaveSealed
    if (ctx.hasFolder) actions += MessageMenuAction.OpenFolder
    if (ctx.hasCaptionOnly) actions += MessageMenuAction.CopyFilename
    if (ctx.hasText && !ctx.hasFile) actions += MessageMenuAction.CopyText
    if (ctx.canRetry) actions += MessageMenuAction.Retry
    if (ctx.canDelete) actions += MessageMenuAction.Delete
    return actions
}
