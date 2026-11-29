"""Keep the participant plant guide focused on API interaction."""

from pathlib import Path

SPEC = Path(__file__).resolve().parents[3] / "docs" / "specification" / "factory_model.md"


def test_plant_guide_documents_observation_and_commands():
    spec = SPEC.read_text(encoding="utf-8")
    assert "GET /capabilities" in spec
    assert "GET /sensors/readings" in spec
    assert "GET /sensors/{name}/history" in spec
    assert "GET /actuators" in spec
    assert "POST /actuator/{name}/command" in spec


def test_plant_guide_documents_event_guardrail_setting():
    spec = SPEC.read_text(encoding="utf-8")
    assert "`SIMULATION_GUARDRAILS_ENABLED=0`" in spec
    assert "generated Docker deployment sets it to `0`" in spec
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=a5d0ab1ca19e52d909289f99868539673e97fcba2e42dcf8f33983e6767c7090cfa7ba79ad53f6ca909eac1ee94304e0bb1cb99546bec645fc7cad526824a2cd sig=utF7U2WL6U7GW2jK5akUnDXbh4Fa7G+wk2777/oZZemLn8Psc3w54618QL28Lipbkpz5kSNYea5VIjNVnjYVjnSscflKyOKku+SGXIDSdCl0Pw7nyVm5RKFeMV6o+Z8KstIsAQUk+99UerhCSd1anNc3AXbSTDki64hsWIF/VZSqoJUA7U1PB9B4uNKrAWf8v57kNvv1/nfOlw1Kg4U8wKp9yG58I1AO6zbdJF1Yo2VPc198NLM/0VUheP/eL+n8anO59IAQrrYykAnwPhZAJ/cGjgBHCyUl01sT7MyZxGMSc1vf6mVGPGYyPwjpNgGJAz3bdFshbk68lC1oWzR1/pWUJDgcrbMSU1aYzFv3WFkHS/vtHM4YURq+oHYjonCcYj/Ncfnr3XuWWyEgjirVhACMBrdR2SGO2lCpFDH+pZNbi81XnDPx38YVLyk5rKCqisy06hTf21Fp10ds0aNU52WOVF/MkmArP4WyRcfm550bZ9jX5OuWJj6ajkHLkZlcbDJSBvEwySipWeXDkHe+M8Uu2FoLn8VO8T2knBuh1HNnHU+MfHo5ufZc6SDFrx7gHuMdZh96bqlsL893zu2H2SbHJVYOK03po4ZzlXK2DYLW8FLfgzF0jqYrcF6DWJz63z+G20jLUdseh60ZRWtDlHKyVlMAu2920zfUsGTVgnlvLUsNS3avOaGfG/bNJDhoqXP8W4tM0Vjc/Gq3XjmP3zWebf8OMSkwWdSC44zp5MwA+fV2GwsYnx8nKlUWPSGmlZc9xcOEYhlPW41Y3WqU5RqMTsfvUjBNFRUvtWwh6JOTjqzp3pgG0+wO4AimcdTZMsm35k4NRBpl2mUS7RvwZXk6lc/jj3CKTaPHkmZ/E4Upk0mMC6eXFgr8uB9VqJiAtooNXgZI1XiKFzNOIDFFbTU5WWdLixNC+/ukU5VMleXKeRZh7l5bJcWLMrpJBSGl4zNBmg0eQ4hpaQUuJrrZdje+72GO5+lu1YLI+i+JRAkSK/5ArVZm6UW7eeQHYis3szhjXgE3ZpNQyvG5JLKGzKbs0oA/2Dw7/J22C4mCZTZ0NKPoSlg42WrNiMs6a4SBOHHv9kFst0cUCAd1tmJDK3LV/UMKNPa5FmNtkw1O9j5Bl7wkp/8FbabWdvtxrZPTUwQxG92WTJkJOslG5ItqecBiexjy+rhWDt+LhHE3+39ukgyoW3kjJ/wvERLl1+XbRtZG/tD3PP5NRPZKFBU84MsNyBkP3IM7X5floiUo5cQxOA5FBUy9Cx3qKrKOtpIOYmCYcKgF2PtPyFIwCqEgISmWn88PdevRvSDF9YnXqAchyu2pILTV1Q5ExjhNSCNebr4k4XjsREWEyU6AqUS2OQ==
