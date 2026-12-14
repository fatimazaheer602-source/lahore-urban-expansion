<?xml version="1.0" encoding="UTF-8"?>
<!-- Cropland to built-up in strong red; other conversions to built-up in orange; any other change in grey. -->
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>change_patches</Name>
    <UserStyle>
      <Title>Change patches</Title>
      <FeatureTypeStyle>
        <Rule>
          <Name>crop_to_built</Name>
          <Title>Cropland to built-up</Title>
          <ogc:Filter><ogc:And>
            <ogc:PropertyIsEqualTo><ogc:PropertyName>from_class</ogc:PropertyName><ogc:Literal>crop</ogc:Literal></ogc:PropertyIsEqualTo>
            <ogc:PropertyIsEqualTo><ogc:PropertyName>to_class</ogc:PropertyName><ogc:Literal>built</ogc:Literal></ogc:PropertyIsEqualTo>
          </ogc:And></ogc:Filter>
          <PolygonSymbolizer>
            <Fill><CssParameter name="fill">#e31a1c</CssParameter><CssParameter name="fill-opacity">0.7</CssParameter></Fill>
            <Stroke><CssParameter name="stroke">#99000d</CssParameter><CssParameter name="stroke-width">0.5</CssParameter></Stroke>
          </PolygonSymbolizer>
        </Rule>
        <Rule>
          <Name>other_to_built</Name>
          <Title>Other class to built-up</Title>
          <ogc:Filter><ogc:And>
            <ogc:PropertyIsNotEqualTo><ogc:PropertyName>from_class</ogc:PropertyName><ogc:Literal>crop</ogc:Literal></ogc:PropertyIsNotEqualTo>
            <ogc:PropertyIsEqualTo><ogc:PropertyName>to_class</ogc:PropertyName><ogc:Literal>built</ogc:Literal></ogc:PropertyIsEqualTo>
          </ogc:And></ogc:Filter>
          <PolygonSymbolizer>
            <Fill><CssParameter name="fill">#fd8d3c</CssParameter><CssParameter name="fill-opacity">0.7</CssParameter></Fill>
          </PolygonSymbolizer>
        </Rule>
        <Rule>
          <Name>other_change</Name>
          <Title>Any other change</Title>
          <ogc:Filter>
            <ogc:PropertyIsNotEqualTo><ogc:PropertyName>to_class</ogc:PropertyName><ogc:Literal>built</ogc:Literal></ogc:PropertyIsNotEqualTo>
          </ogc:Filter>
          <PolygonSymbolizer>
            <Fill><CssParameter name="fill">#969696</CssParameter><CssParameter name="fill-opacity">0.6</CssParameter></Fill>
          </PolygonSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>
