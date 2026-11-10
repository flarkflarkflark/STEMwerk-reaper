local M = {}

M.WORKFLOW_DEREVERB = "dereverb"
M.SOURCE_NORMAL = "normal"
M.MODEL_FILENAME = "Reverb_HQ_By_FoxJoy.onnx"
M.MODEL_MIN_BYTES = 66780123
M.EXPECTED_STEMS = { "dry", "reverb" }

function M.isDereverbMode(mode)
    return tostring(mode or "") == M.WORKFLOW_DEREVERB
end

function M.isDereverbSource(source)
    return tostring(source or "") == M.SOURCE_NORMAL
end

function M.buildDereverbRunOptions()
    return {
        workflowMode = M.WORKFLOW_DEREVERB,
        workflowSource = M.SOURCE_NORMAL,
    }
end

function M.dereverbAssets()
    return { { name = M.MODEL_FILENAME, minBytes = M.MODEL_MIN_BYTES } }
end

return M
