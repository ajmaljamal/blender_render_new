using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;

public class Main : MonoBehaviour
{
    public Button RenderButton;
    public Button ResetButton;
    public RawImage OutputImage;
    public GameObject RenderingLabel;

    private bool _renderStarted;

    private void Update()
    {
        RenderingLabel.SetActive(_renderStarted);
        if (_renderStarted && Blender.instance)
        {
            if(Blender.instance.state == Blender.State.Finished)
            {
                ShowImage(Blender.instance.GetOutputTexture());
                RenderButton.enabled = true;
                ResetButton.enabled = true;
                _renderStarted = false;
               
            }
        }
    }

    public void OnClickRenderButton()
    {
        _renderStarted = true;
        Blender.instance.Render("/Users/ajmaljamal/Desktop/blender_render/output.png");
        RenderButton.enabled = false;
        ResetButton.enabled = false;
    }

    public void OnClickResetButton()
    {
        Blender.instance.Init();
        ShowImage(null);
    }

    public void ShowImage(Texture2D texture)
    {
        if(OutputImage != null)
        {
            OutputImage.texture = texture;
            OutputImage.gameObject.SetActive(texture != null);
        }
    }
}
