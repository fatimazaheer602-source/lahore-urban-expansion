<?xml version="1.0" encoding="UTF-8"?>
<!-- Share of each 1 km cell converted from cropland to built-up. -->
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>hotspots</Name>
    <UserStyle>
      <Title>Conversion hotspots</Title>
      <FeatureTypeStyle>
        <Rule>
          <Title>Under 2%</Title>
          <ogc:Filter><ogc:PropertyIsLessThan><ogc:PropertyName>share</ogc:PropertyName><ogc:Literal>0.02</ogc:Literal></ogc:PropertyIsLessThan></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#fee5d9</CssParameter><CssParameter name="fill-opacity">0.75</CssParameter></Fill></PolygonSymbolizer>
        </Rule>
        <Rule>
          <Title>2 to 10%</Title>
          <ogc:Filter><ogc:And>
            <ogc:PropertyIsGreaterThanOrEqualTo><ogc:PropertyName>share</ogc:PropertyName><ogc:Literal>0.02</ogc:Literal></ogc:PropertyIsGreaterThanOrEqualTo>
            <ogc:PropertyIsLessThanOrEqualTo><ogc:PropertyName>share</ogc:PropertyName><ogc:Literal>0.10</ogc:Literal></ogc:PropertyIsLessThanOrEqualTo>
          </ogc:And></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#fc9272</CssParameter><CssParameter name="fill-opacity">0.75</CssParameter></Fill></PolygonSymbolizer>
        </Rule>
        <Rule>
          <Title>Over 10%</Title>
          <ogc:Filter><ogc:PropertyIsGreaterThan><ogc:PropertyName>share</ogc:PropertyName><ogc:Literal>0.10</ogc:Literal></ogc:PropertyIsGreaterThan></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#de2d26</CssParameter><CssParameter name="fill-opacity">0.75</CssParameter></Fill></PolygonSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>
